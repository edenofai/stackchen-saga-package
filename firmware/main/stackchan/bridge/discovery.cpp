#include "discovery.h"

#include "settings.h"
#include "system_info.h"

#include <esp_http_client.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <esp_timer.h>
#include <mdns.h>
#include <psa/crypto.h>

#include <algorithm>
#include <array>
#include <memory>
#include <string_view>
#include <vector>

namespace stackchan::bridge {
namespace {

std::string Hex(const uint8_t* bytes, size_t size)
{
    constexpr char digits[] = "0123456789abcdef";
    std::string text;
    text.reserve(size * 2);
    for (size_t i = 0; i < size; ++i) {
        text += digits[bytes[i] >> 4];
        text += digits[bytes[i] & 15];
    }
    return text;
}

template <size_t Size>
std::string RandomHex()
{
    std::array<uint8_t, Size> bytes;
    if (psa_crypto_init() != PSA_SUCCESS || psa_generate_random(bytes.data(), Size) != PSA_SUCCESS) return {};
    return Hex(bytes.data(), Size);
}

std::string Sign(const std::string& key, const std::string& message)
{
    constexpr auto algorithm        = PSA_ALG_HMAC(PSA_ALG_SHA_256);
    psa_key_attributes_t attributes = PSA_KEY_ATTRIBUTES_INIT;
    psa_set_key_type(&attributes, PSA_KEY_TYPE_HMAC);
    psa_set_key_usage_flags(&attributes, PSA_KEY_USAGE_SIGN_MESSAGE);
    psa_set_key_algorithm(&attributes, algorithm);
    psa_key_id_t handle = PSA_KEY_ID_NULL;
    if (psa_crypto_init() != PSA_SUCCESS ||
        psa_import_key(&attributes, reinterpret_cast<const uint8_t*>(key.data()), key.size(), &handle) != PSA_SUCCESS) {
        return {};
    }
    uint8_t digest[32];
    size_t length = 0;
    auto status   = psa_mac_compute(handle, algorithm, reinterpret_cast<const uint8_t*>(message.data()), message.size(),
                                    digest, sizeof(digest), &length);
    psa_destroy_key(handle);
    return status == PSA_SUCCESS ? Hex(digest, length) : "";
}

// Only the non-secret key identifier, device ID and a fresh nonce go to an unverified service.
Route Probe(const std::string& address, const std::string& key, const std::string& identity)
{
    auto nonce = RandomHex<16>();
    if (nonce.empty()) return {};
    auto device = SystemInfo::GetMacAddress();
    // Bound TCP connect too: the board HTTP wrapper waits 10 seconds on a stale DHCP address.
    const auto url = "http://" + address + "/xiaozhi/discover";
    esp_http_client_config_t config{};
    config.url                   = url.c_str();
    config.method                = HTTP_METHOD_POST;
    config.timeout_ms            = 1200;
    config.disable_auto_redirect = true;
    std::unique_ptr<esp_http_client, decltype(&esp_http_client_cleanup)> client(esp_http_client_init(&config),
                                                                              esp_http_client_cleanup);
    auto* http = client.get();
    if (!http) return {};
    esp_http_client_set_header(http, "StackChan-Key", identity.c_str());
    esp_http_client_set_header(http, "StackChan-Nonce", nonce.c_str());
    esp_http_client_set_header(http, "Device-Id", device.c_str());
    const auto deadline = esp_timer_get_time() + config.timeout_ms * 1000;
    auto remaining = [&]() {
        auto ms = (deadline - esp_timer_get_time()) / 1000;
        return ms > 0 && esp_http_client_set_timeout_ms(http, ms) == ESP_OK;
    };
    // 16 random bytes and a SHA-256 MAC, both encoded as hex. Bound reads from unknown peers.
    constexpr int reply_size = 96;
    if (esp_http_client_open(http, 0) != ESP_OK || !remaining() ||
        esp_http_client_fetch_headers(http) != reply_size || esp_http_client_get_status_code(http) != 200)
        return {};
    std::string reply(reply_size, '\0');
    size_t offset = 0;
    while (offset < reply.size()) {
        if (!remaining()) return {};
        auto count = esp_http_client_read(http, reply.data() + offset, reply.size() - offset);
        if (count <= 0) return {};
        offset += count;
    }
    auto context = address + "/" + device + "/" + nonce + "/" + reply.substr(0, 32);
    if (Sign(key, "bridge/" + context) != reply.substr(32)) return {};
    Route route{address, Sign(key, "voice/" + context), Sign(key, "battery/" + context)};
    if (route.voice.empty() || route.battery.empty()) return {};
    ESP_LOGI("Bridge", "Verified StackChan bridge at %s", address.c_str());
    return route;
}

std::vector<std::string> Browse()
{
    std::vector<std::string> addresses;
    if (mdns_init() != ESP_OK) return addresses;
    mdns_result_t* results = nullptr;
    constexpr size_t limit = 6;
    mdns_query_ptr("_stackchan", "_tcp", 1500, limit, &results);
    for (auto* service = results; service && addresses.size() < limit; service = service->next) {
        if (!service->port) continue;
        auto add = [&](const esp_ip4_addr_t& ip) {
            char host[16];
            if (!esp_ip4addr_ntoa(&ip, host, sizeof(host))) return;
            auto address = std::string(host) + ":" + std::to_string(service->port);
            if (std::find(addresses.begin(), addresses.end(), address) == addresses.end()) {
                addresses.push_back(address);
            }
        };
        for (auto* ip = service->addr; ip && addresses.size() < limit; ip = ip->next) {
            if (ip->addr.type == ESP_IPADDR_TYPE_V4) add(ip->addr.u_addr.ip4);
        }
        // SRV can arrive without an accompanying address record.
        if (!service->addr && service->hostname) {
            esp_ip4_addr_t resolved{};
            if (mdns_query_a(service->hostname, 400, &resolved) == ESP_OK) add(resolved);
        }
    }
    if (results) mdns_query_results_free(results);
    mdns_free();
    return addresses;
}

}  // namespace

std::string NewKey()
{
    return RandomHex<12>();
}

std::string DisplayCode(const std::string& key)
{
    if (key.empty()) return {};
    auto check = Sign(key, "stackchan-id");
    if (check.empty()) return {};
    auto code = key + check.substr(0, 4);
    std::string display;
    for (size_t i = 0; i < code.size(); i += 4) {
        if (i) display += i == 16 ? '\n' : ' ';
        display += code.substr(i, 4);
    }
    return display;
}

Pairing ReadPairing(const std::string& url)
{
    auto saved = Settings("saga").GetString("bridge_key");
    if (saved == kManual) return {};
    if (!saved.empty()) return {saved, true};

    // Only URLs in the existing local bridge format opt into automatic migration.
    constexpr std::string_view prefix = "/xiaozhi/ota/";
    const auto path                   = url.find('/', 7);
    if (!url.starts_with("http://") || path == std::string::npos || path == 7 ||
        url.compare(path, prefix.size(), prefix) != 0)
        return {};
    auto key = url.substr(path + prefix.size());
    if (key.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-") != std::string::npos)
        return {};
    return {key, false};
}

Route Resolve(const std::string& key, const std::string& cached)
{
    if (key.empty()) return {};
    const auto identity = Sign(key, "stackchan-id").substr(0, 16);
    if (identity.empty()) return {};
    if (!cached.empty()) {
        auto route = Probe(cached, key, identity);
        if (!route.address.empty()) return route;
    }
    for (const auto& address : Browse()) {
        if (address == cached) continue;
        auto route = Probe(address, key, identity);
        if (!route.address.empty()) return route;
    }
    return {};
}

}  // namespace stackchan::bridge
