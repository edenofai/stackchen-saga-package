// SPDX-License-Identifier: MIT
#include "scene.h"
#include <algorithm>
#include <charconv>

namespace stackchan::show {
namespace {

std::string_view Take(std::string_view& input, char separator)
{
    const auto end = input.find(separator);
    const auto token = input.substr(0, end);
    input.remove_prefix(end == input.npos ? input.size() : end + 1);
    return token;
}

bool Number(std::string_view& line, int& out, int low, int high)
{
    const auto token = Take(line, ' ');
    const auto end = token.data() + token.size();
    const auto result = std::from_chars(token.data(), end, out);
    return result.ec == std::errc{} && result.ptr == end && out >= low && out <= high;
}

bool Point(std::string_view& line, int& x, int& y)
{
    // Allow coordinates one screen beyond each edge. LVGL clips the drawing.
    return Number(line, x, -kScreenWidth, 2 * kScreenWidth - 1) &&
           Number(line, y, -kScreenHeight, 2 * kScreenHeight - 1);
}

bool ValidLabel(std::string_view text)
{
    if (text.size() > 96 || text.find_first_not_of(' ') == text.npos) return false;
    // The Montserrat text glyphs are printable ASCII plus ° and •.
    while (!text.empty()) {
        const char c = text.front();
        if (c >= ' ' && c <= '~') text.remove_prefix(1);
        else if (text.compare(0, 2, "°") == 0) text.remove_prefix(2);
        else if (text.compare(0, 3, "•") == 0) text.remove_prefix(3);
        else return false;
    }
    return true;
}

bool ParseCommand(std::string_view kind, std::string_view line, Command& cmd)
{
    const auto rgb = Take(line, ' ');
    if (rgb.size() != 6) return false;
    const auto color = std::from_chars(rgb.data(), rgb.data() + 6, cmd.color, 16);
    if (color.ec != std::errc{} || color.ptr != rgb.data() + 6) return false;
    if (!Point(line, cmd.x, cmd.y)) return false;

    if (kind == "rect") {
        cmd.kind = Kind::Rect;
        if (!Number(line, cmd.width, 1, kScreenWidth) || !Number(line, cmd.height, 1, kScreenHeight)) return false;
    } else if (kind == "circle" || kind == "ring") {
        cmd.kind = kind == "circle" ? Kind::Circle : Kind::Ring;
        if (!Number(line, cmd.radius, 1, kMaxRadius)) return false;
        if (cmd.kind == Kind::Ring && !Number(line, cmd.stroke, 1, kMaxStroke)) return false;
    } else if (kind == "line") {
        cmd.kind = Kind::Line;
        if (!Point(line, cmd.x2, cmd.y2) || !Number(line, cmd.stroke, 1, kMaxStroke)) return false;
    } else if (kind == "label") {
        cmd.kind = Kind::Label;
        if (!Number(line, cmd.font_size, 16, 24) || cmd.font_size % 4 != 0) return false;
        if (!ValidLabel(line)) return false;
        cmd.text = line;
        return true;
    } else {
        return false;
    }
    return line.empty();
}

bool ParseProp(std::string_view token, Kind target_kind, AnimProp& prop, int& low, int& high)
{
    if (token == "x") { prop = AnimProp::X; low = -kScreenWidth; high = 2 * kScreenWidth - 1; return true; }
    if (token == "y") { prop = AnimProp::Y; low = -kScreenHeight; high = 2 * kScreenHeight - 1; return true; }
    if (token == "w" && target_kind == Kind::Rect) { prop = AnimProp::W; low = 1; high = kScreenWidth; return true; }
    if (token == "h" && target_kind == Kind::Rect) { prop = AnimProp::H; low = 1; high = kScreenHeight; return true; }
    if (token == "radius" && (target_kind == Kind::Circle || target_kind == Kind::Ring)) {
        prop = AnimProp::Radius; low = 1; high = kMaxRadius; return true;
    }
    if (token == "width" && (target_kind == Kind::Ring || target_kind == Kind::Line)) {
        prop = AnimProp::Stroke; low = 1; high = kMaxStroke; return true;
    }
    if (token == "x2" && target_kind == Kind::Line) { prop = AnimProp::X2; low = -kScreenWidth; high = 2 * kScreenWidth - 1; return true; }
    if (token == "y2" && target_kind == Kind::Line) { prop = AnimProp::Y2; low = -kScreenHeight; high = 2 * kScreenHeight - 1; return true; }
    return false;
}

bool ParseEase(std::string_view token, AnimEase& out)
{
    if (token == "linear") out = AnimEase::Linear;
    else if (token == "ease_in") out = AnimEase::EaseIn;
    else if (token == "ease_out") out = AnimEase::EaseOut;
    else if (token == "ease_in_out") out = AnimEase::EaseInOut;
    else if (token == "overshoot") out = AnimEase::Overshoot;
    else if (token == "bounce") out = AnimEase::Bounce;
    else return false;
    return true;
}

bool ParseMode(std::string_view token, AnimMode& out)
{
    if (token == "once") out = AnimMode::Once;
    else if (token == "loop") out = AnimMode::Loop;
    else if (token == "pingpong") out = AnimMode::PingPong;
    else return false;
    return true;
}

bool ParseTiming(std::string_view& line, Animation& anim)
{
    return Number(line, anim.duration_ms, kMinAnimMs, kMaxAnimMs) &&
           ParseEase(Take(line, ' '), anim.ease) &&
           ParseMode(Take(line, ' '), anim.mode) &&
           Number(line, anim.delay_ms, 0, kMaxAnimMs) &&
           line.empty();
}

bool ParseAnimation(std::string_view kind, std::string_view line, const std::vector<Command>& commands, Animation& anim)
{
    if (commands.empty()) return false;
    int target = 0;
    if (!Number(line, target, 0, static_cast<int>(commands.size()) - 1)) return false;
    anim.target = static_cast<size_t>(target);

    if (kind == "anim") {
        int low = 0, high = 0;
        if (!ParseProp(Take(line, ' '), commands[anim.target].kind, anim.prop, low, high)) return false;
        return Number(line, anim.from, low, high) && Number(line, anim.to, low, high) && ParseTiming(line, anim);
    }
    anim.prop = AnimProp::Orbit;
    return Point(line, anim.cx, anim.cy) &&
           Number(line, anim.orbit_r, 1, kScreenWidth) &&
           Number(line, anim.from, -3600, 3600) &&
           Number(line, anim.to, -3600, 3600) &&
           ParseTiming(line, anim);
}

}  // namespace

std::optional<Scene> Parse(std::string_view source)
{
    if (source.empty() || source.size() > kMaxBytes) return std::nullopt;
    const size_t lines = std::count(source.begin(), source.end(), '\n') + (source.back() != '\n');
    if (lines > kMaxCommands + kMaxAnimations) return std::nullopt;
    Scene scene;
    scene.commands.reserve(std::min(lines, kMaxCommands));
    while (!source.empty()) {
        std::string_view line = Take(source, '\n');
        const auto kind = Take(line, ' ');
        if (kind == "anim" || kind == "orbit") {
            if (scene.animations.size() >= kMaxAnimations) return std::nullopt;
            if (!ParseAnimation(kind, line, scene.commands, scene.animations.emplace_back())) return std::nullopt;
        } else {
            if (scene.commands.size() >= kMaxCommands) return std::nullopt;
            if (!ParseCommand(kind, line, scene.commands.emplace_back())) return std::nullopt;
        }
    }
    if (scene.commands.empty()) return std::nullopt;
    return scene;
}

}  // namespace stackchan::show
