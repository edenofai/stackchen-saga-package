#include "websocket_protocol.h"
#include "application.h"
#include "board.h"
#include "display.h"
#include "settings.h"
#include "system_info.h"

#include <esp_log.h>
#include <arpa/inet.h>
#include <cJSON.h>
#include <cstdlib>
#include <cstring>
#include "assets/lang_config.h"
#include <stackchan/lipsync/viseme.h>

#define TAG "WS"

using stackchan::lipsync::Visemes;

namespace {
constexpr EventBits_t kServerHelloEvent = BIT0;
constexpr EventBits_t kDisconnectedEvent = BIT1;
constexpr EventBits_t kHandshakeEvents = kServerHelloEvent | kDisconnectedEvent;
}  // namespace

WebsocketProtocol::WebsocketProtocol() { event_group_handle_ = xEventGroupCreate(); }

WebsocketProtocol::~WebsocketProtocol() {
    channel_state_ = ChannelState::kClosed;
    websocket_.reset();
    vEventGroupDelete(event_group_handle_);
}

bool WebsocketProtocol::Start() {
    // Only connect to server when audio channel is needed
    return true;
}

bool WebsocketProtocol::SendAudio(std::unique_ptr<AudioStreamPacket> packet) {
    if (websocket_ == nullptr || !websocket_->IsConnected()) {
        return false;
    }

    if (version_ == 2) {
        std::string serialized;
        serialized.resize(sizeof(BinaryProtocol2) + packet->payload.size());
        auto bp2 = (BinaryProtocol2*)serialized.data();
        bp2->version = htons(version_);
        bp2->type = 0;
        bp2->reserved = 0;
        bp2->timestamp = htonl(packet->timestamp);
        bp2->payload_size = htonl(packet->payload.size());
        memcpy(bp2->payload, packet->payload.data(), packet->payload.size());

        return websocket_->Send(serialized.data(), serialized.size(), true);
    } else if (version_ == 3) {
        std::string serialized;
        serialized.resize(sizeof(BinaryProtocol3) + packet->payload.size());
        auto bp3 = (BinaryProtocol3*)serialized.data();
        bp3->type = 0;
        bp3->reserved = 0;
        bp3->payload_size = htons(packet->payload.size());
        memcpy(bp3->payload, packet->payload.data(), packet->payload.size());

        return websocket_->Send(serialized.data(), serialized.size(), true);
    } else {
        return websocket_->Send(packet->payload.data(), packet->payload.size(), true);
    }
}

bool WebsocketProtocol::SendText(const std::string& text) {
    if (websocket_ == nullptr || !websocket_->IsConnected()) {
        return false;
    }

    if (!websocket_->Send(text)) {
        ESP_LOGE(TAG, "Failed to send text: %s", text.c_str());
        SetError(Lang::Strings::SERVER_ERROR);
        return false;
    }

    return true;
}

bool WebsocketProtocol::IsAudioChannelOpened() const {
    return channel_state_ == ChannelState::kOpen && websocket_ && websocket_->IsConnected() &&
           !error_occurred_ && !IsTimeout();
}

void WebsocketProtocol::CloseAudioChannel(bool send_goodbye) {
    (void)send_goodbye;  // Websocket doesn't need to send goodbye message
    const auto previous = channel_state_.exchange(ChannelState::kClosed);
    websocket_.reset();
    Visemes().SetEnabled(false);
    if (previous == ChannelState::kOpen && on_audio_channel_closed_) {
        on_audio_channel_closed_();
    }
}

bool WebsocketProtocol::OpenAudioChannel() {
    // Retire the old socket before registering callbacks for the new attempt.
    channel_state_ = ChannelState::kClosed;
    websocket_.reset();
    const auto& bridge = Application::GetInstance().BridgeRoute();
    const bool discovered = !bridge.address.empty();
    Settings settings("websocket", false);
    std::string url = discovered ? bridge.websocket() : settings.GetString("url");
    std::string token = discovered ? bridge.voice : settings.GetString("token");
    int version = discovered ? 3 : settings.GetInt("version");
    if (version != 0) {
        version_ = version;
    }

    error_occurred_ = false;
    Visemes().SetEnabled(false);  // until this server's hello offers lip-sync again

    auto network = Board::GetInstance().GetNetwork();
    websocket_ = network->CreateWebSocket(1);
    if (websocket_ == nullptr) {
        ESP_LOGE(TAG, "Failed to create websocket");
        return false;
    }
    if (!token.empty()) {
        // If token not has a space, add "Bearer " prefix
        if (token.find(" ") == std::string::npos) {
            token = "Bearer " + token;
        }
        websocket_->SetHeader("Authorization", token.c_str());
    }
    websocket_->SetHeader("Protocol-Version", std::to_string(version_).c_str());
    websocket_->SetHeader("Device-Id", SystemInfo::GetMacAddress().c_str());
    websocket_->SetHeader("Client-Id", Board::GetInstance().GetUuid().c_str());

    websocket_->OnData([this](const char* data, size_t len, bool binary) {
        last_incoming_time_ = std::chrono::steady_clock::now();
        if (binary) {
            if (on_incoming_audio_ != nullptr) {
                // With Saga lip-sync the frame's mouth poses lead the Opus data. A packet whose length
                // or poses are wrong is dropped whole.
                auto deliver = [this](const uint8_t* payload, size_t size, uint32_t timestamp) {
                    uint16_t visemes = stackchan::lipsync::kNoVisemes;
                    if (Visemes().enabled()) {
                        if (!stackchan::lipsync::ParseVisemes(payload, size, visemes)) {
                            return;
                        }
                        payload += 2;
                        size -= 2;
                    }
                    auto packet = std::make_unique<AudioStreamPacket>(AudioStreamPacket{
                        .sample_rate = server_sample_rate_,
                        .frame_duration = server_frame_duration_,
                        .timestamp = timestamp,
                        .payload = std::vector<uint8_t>(payload, payload + size)});
                    packet->visemes = visemes;
                    on_incoming_audio_(std::move(packet));
                };
                if (version_ == 2) {
                    BinaryProtocol2* bp2 = (BinaryProtocol2*)data;
                    if (len >= sizeof(*bp2) && ntohl(bp2->payload_size) <= len - sizeof(*bp2)) {
                        deliver(bp2->payload, ntohl(bp2->payload_size), ntohl(bp2->timestamp));
                    }
                } else if (version_ == 3) {
                    BinaryProtocol3* bp3 = (BinaryProtocol3*)data;
                    if (len >= sizeof(*bp3) && ntohs(bp3->payload_size) <= len - sizeof(*bp3)) {
                        deliver(bp3->payload, ntohs(bp3->payload_size), 0);
                    }
                } else {
                    deliver((const uint8_t*)data, len, 0);
                }
            }
        } else {
            // Parse JSON data
            auto root = cJSON_ParseWithLength(data, len);
            auto type = cJSON_GetObjectItem(root, "type");
            if (cJSON_IsString(type)) {
                if (strcmp(type->valuestring, "hello") == 0) {
                    ParseServerHello(root);
                } else {
                    if (on_incoming_json_ != nullptr) {
                        on_incoming_json_(root);
                    }
                }
            } else {
                ESP_LOGE(TAG, "Missing message type, data: %s", std::string(data, len).c_str());
            }
            cJSON_Delete(root);
        }
    });

    websocket_->OnDisconnected([this]() {
        ESP_LOGI(TAG, "Websocket disconnected");
        Visemes().SetEnabled(false);
        const auto previous = channel_state_.exchange(ChannelState::kClosed);
        if (previous == ChannelState::kOpening) {
            xEventGroupSetBits(event_group_handle_, kDisconnectedEvent);
        } else if (previous == ChannelState::kOpen && on_audio_channel_closed_) {
            on_audio_channel_closed_();
        }
    });

    ESP_LOGI(TAG, "Connecting to websocket server: %s with version: %d", url.c_str(), version_);
    // Manual connections reuse their configured credentials. A paired attempt uses one ticket.
    const int kRetries = std::size(kBridgeRetryDelaysSec);
    auto display = Board::GetInstance().GetDisplay();
    int retry = 0;
    for (;; ++retry) {
        xEventGroupClearBits(event_group_handle_, kHandshakeEvents);
        channel_state_ = ChannelState::kOpening;
        auto connected = websocket_->Connect(url.c_str());
        if (connected) {
            break;
        }
        ESP_LOGE(TAG, "Failed to connect to websocket server (retries used: %d/%d): %s", retry,
                 kRetries, connected.error().ToString().c_str());
        if (discovered || retry == kRetries) {
            CloseAudioChannel();
            if (!discovered) {
                SetError(Lang::Strings::SERVER_NOT_CONNECTED, url);
            }
            return false;
        }
        const int delay_sec = kBridgeRetryDelaysSec[retry];
        char notice[96];
        snprintf(notice, sizeof(notice), Lang::Strings::BRIDGE_RETRY, retry + 1, kRetries,
                 delay_sec);
        if (display) {
            display->SetChatMessage("system", notice);
        }
        vTaskDelay(pdMS_TO_TICKS(delay_sec * 1000));
    }
    if (retry > 0 && display) {
        display->SetChatMessage("system", "");
    }

    const auto message = GetHelloMessage();
    const bool sent = discovered ? websocket_->IsConnected() && websocket_->Send(message)
                                 : SendText(message);
    if (!sent) {
        CloseAudioChannel();
        return false;
    }

    // Wait for server hello
    const auto bits =
        xEventGroupWaitBits(event_group_handle_, kHandshakeEvents, pdTRUE, pdFALSE,
                            pdMS_TO_TICKS(10000));
    auto opening = ChannelState::kOpening;
    // Commit the hello and classify disconnects with the same atomic state.
    if (!(bits & kServerHelloEvent) || !websocket_->IsConnected() ||
        !channel_state_.compare_exchange_strong(opening, ChannelState::kOpen)) {
        ESP_LOGE(TAG, "WebSocket closed or timed out while waiting for server hello");
        CloseAudioChannel();
        if (!discovered) {
            SetError(Lang::Strings::SERVER_TIMEOUT);
        }
        return false;
    }

    if (on_audio_channel_opened_ != nullptr) {
        on_audio_channel_opened_();
    }

    return true;
}

std::string WebsocketProtocol::GetHelloMessage() {
    cJSON* root = cJSON_CreateObject();
    cJSON_AddStringToObject(root, "type", "hello");
    cJSON_AddNumberToObject(root, "version", version_);
    if (const char* system_tz = std::getenv("TZ"); system_tz && *system_tz) {
        cJSON_AddStringToObject(root, "timezone", system_tz);
    }
    cJSON* features = cJSON_CreateObject();
#if CONFIG_USE_SERVER_AEC
    cJSON_AddBoolToObject(features, "aec", true);
#endif
    cJSON_AddBoolToObject(features, "mcp", true);
    cJSON_AddBoolToObject(features, "saga_viseme_v1", true);
    cJSON_AddItemToObject(root, "features", features);
    AddTextFontCapabilities(root);
    cJSON_AddStringToObject(root, "transport", "websocket");
    cJSON* audio_params = cJSON_CreateObject();
    cJSON_AddStringToObject(audio_params, "format", "opus");
    cJSON_AddNumberToObject(audio_params, "sample_rate", 16000);
    cJSON_AddNumberToObject(audio_params, "channels", 1);
    cJSON_AddNumberToObject(audio_params, "frame_duration", OPUS_FRAME_DURATION_MS);
    cJSON_AddItemToObject(root, "audio_params", audio_params);
    auto json_str = cJSON_PrintUnformatted(root);
    std::string message(json_str);
    cJSON_free(json_str);
    cJSON_Delete(root);
    return message;
}

void WebsocketProtocol::ParseServerHello(const cJSON* root) {
    auto transport = cJSON_GetObjectItem(root, "transport");
    if (!cJSON_IsString(transport)) {
        ESP_LOGE(TAG, "Missing or non-string transport in server hello");
        return;
    }
    if (strcmp(transport->valuestring, "websocket") != 0) {
        ESP_LOGE(TAG, "Unsupported transport: %s", transport->valuestring);
        return;
    }

    auto session_id = cJSON_GetObjectItem(root, "session_id");
    if (cJSON_IsString(session_id)) {
        session_id_ = session_id->valuestring;
        ESP_LOGI(TAG, "Session ID: %s", session_id_.c_str());
    }

    // Only a server that echoes the feature sends mouth poses ahead of each frame's Opus data.
    auto visemes = cJSON_GetObjectItem(cJSON_GetObjectItem(root, "features"), "saga_viseme_v1");
    Visemes().SetEnabled(cJSON_IsTrue(visemes));
    ESP_LOGI(TAG, "Lip-sync: %s", cJSON_IsTrue(visemes) ? "on" : "off");

    auto audio_params = cJSON_GetObjectItem(root, "audio_params");
    if (cJSON_IsObject(audio_params)) {
        auto sample_rate = cJSON_GetObjectItem(audio_params, "sample_rate");
        if (cJSON_IsNumber(sample_rate)) {
            server_sample_rate_ = sample_rate->valueint;
        }
        auto frame_duration = cJSON_GetObjectItem(audio_params, "frame_duration");
        if (cJSON_IsNumber(frame_duration)) {
            server_frame_duration_ = frame_duration->valueint;
        }
    }

    xEventGroupSetBits(event_group_handle_, kServerHelloEvent);
}
