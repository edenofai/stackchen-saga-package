#include "speech_wake_word.h"

#include <esp_log.h>
#include <freertos/idf_additions.h>

#include <algorithm>
#include <iterator>

SpeechWakeWord::~SpeechWakeWord() {
    Stop();
    if (worker_) {
        // Wait for any in-flight detect() before releasing the model or queue.
        Block end{};
        xQueueSend(queue_, &end, portMAX_DELAY);
        while (eTaskGetState(worker_) != eSuspended) {
            vTaskDelay(1);
        }
        vTaskDeleteWithCaps(worker_);
    }
    if (queue_) {
        vQueueDeleteWithCaps(queue_);
    }
}

bool SpeechWakeWord::Initialize(AudioCodec* codec, srmodel_list_t* models) {
    if (!CustomWakeWord::Initialize(codec, models)) {
        return false;
    }
    CustomWakeWord::OnWakeWordDetected([this](const std::string&) { match_ = worker_session_; });
    // About one second of backlog. The worker drains it concurrently with capture.
    queue_ = xQueueCreateWithCaps(64, sizeof(Block), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!queue_ ||
        xTaskCreateWithCaps([](void* arg) { static_cast<SpeechWakeWord*>(arg)->Run(); }, "wake_mn",
                            6144, this, 2, &worker_, MALLOC_CAP_SPIRAM) != pdPASS) {
        ESP_LOGE("SpeechWakeWord", "Failed to allocate MultiNet worker");
        return false;
    }
    ESP_LOGI("SpeechWakeWord", "MultiNet speech gate enabled");
    return true;
}

void SpeechWakeWord::Start() { session_.fetch_or(1); }

void SpeechWakeWord::Stop() {
    auto active = session_.load();
    if (active & 1) {
        session_.compare_exchange_strong(active, active + 1);
    }
}

void SpeechWakeWord::OnWakeWordDetected(std::function<void(const std::string&)> callback) {
    callback_ = std::move(callback);
}

bool SpeechWakeWord::Enqueue(const int16_t* data, size_t count, bool& begin) {
    Block block{};
    while (count) {
        block.session = input_session_;
        block.begin = begin;
        block.count = std::min(count, std::size(block.data));
        std::copy_n(data, block.count, block.data);
        if (xQueueSend(queue_, &block, 0) != pdTRUE) {
            window_.DropUntilQuiet();
            ESP_LOGW("SpeechWakeWord", "Skipped remainder of speech window");
            return false;
        }
        begin = false;
        data += block.count;
        count -= block.count;
    }
    return true;
}

void SpeechWakeWord::FeedFrame(const afe_fetch_result_t& frame) {
    auto session = session_.load();
    if (!(session & 1)) {
        return;
    }
    if (session != input_session_) {
        input_session_ = session;
        window_ = {};
    }
    // Publish on the AFE task as before. The worker stops updating the word after a match.
    if (match_.load() == session) {
        if (session_.compare_exchange_strong(session, session + 1) && callback_) {
            callback_(GetLastDetectedWakeWord());
        }
        return;
    }
    if (!frame.data || frame.data_size <= 0) {
        return;
    }
    const size_t count = frame.data_size / sizeof(int16_t);
    const auto action = window_.Advance(frame.vad_state == VAD_SPEECH, count);
    if (action == SpeechWindow::Action::Skip) {
        return;
    }
    bool begin = action == SpeechWindow::Action::Begin;
    // ESP-SR caches the start of speech while the VAD is deciding. Keep the initial "Hi".
    if (begin && frame.vad_cache && frame.vad_cache_size > 0 &&
        !Enqueue(frame.vad_cache, frame.vad_cache_size / sizeof(int16_t), begin)) {
        return;
    }
    Enqueue(frame.data, count, begin);
}

void SpeechWakeWord::Run() {
    Block block;
    unsigned blocks = 0;
    while (xQueueReceive(queue_, &block, portMAX_DELAY) == pdTRUE && block.count) {
        if (block.session != session_.load() || block.session == match_.load()) {
            continue;
        }
        if (block.begin) {
            worker_session_ = block.session;
            BeginSpeechWindow();
        }
        if (worker_session_ == block.session) {
            FeedMono(block.data, block.count);
            // An extended backlog must still leave time for idle tasks on both cores.
            if (++blocks == 8) {
                blocks = 0;
                vTaskDelay(1);
            }
        }
    }
    vTaskSuspend(nullptr);
}
