#pragma once

#include <string>

namespace stackchan::bridge {

// A deliberate choice of the manual URL takes precedence over legacy token discovery.
inline constexpr char kManual[] = "manual";

struct Pairing {
    std::string key;
    bool required = false;  // Never fall back to another service after pairing.
};

// A route lives in RAM. Never persist a DHCP address or a short-lived voice ticket in NVS.
struct Route {
    std::string address;
    std::string voice;
    std::string battery;

    std::string websocket() const
    {
        return "ws://" + address + "/xiaozhi/ws";
    }
};

std::string NewKey();
std::string DisplayCode(const std::string& key);
Pairing ReadPairing(const std::string& ota_url);
Route Resolve(const std::string& key, const std::string& cached);

}  // namespace stackchan::bridge
