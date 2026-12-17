// SPDX-License-Identifier: MIT
#include "scene.h"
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
    const auto end = line.data() + line.size();
    const auto result = std::from_chars(line.data(), end, out);
    if (result.ec != std::errc{} || out < low || out > high) return false;
    line.remove_prefix(result.ptr - line.data());
    if (!line.empty()) {
        if (line.front() != ' ') return false;
        line.remove_prefix(1);
    }
    return true;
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

struct Property {
    AnimProp prop;
    int low;
    int high;
};

std::optional<Property> ParseProp(std::string_view token, Kind kind)
{
    if (token == "x" || (token == "x2" && kind == Kind::Line)) {
        return Property{token == "x" ? AnimProp::X : AnimProp::X2, -kScreenWidth, 2 * kScreenWidth - 1};
    }
    if (token == "y" || (token == "y2" && kind == Kind::Line)) {
        return Property{token == "y" ? AnimProp::Y : AnimProp::Y2, -kScreenHeight, 2 * kScreenHeight - 1};
    }
    if (token == "w" && kind == Kind::Rect) return Property{AnimProp::W, 1, kScreenWidth};
    if (token == "h" && kind == Kind::Rect) return Property{AnimProp::H, 1, kScreenHeight};
    if (token == "radius" && (kind == Kind::Circle || kind == Kind::Ring)) return Property{AnimProp::Radius, 1, kMaxRadius};
    if (token == "width" && (kind == Kind::Ring || kind == Kind::Line)) return Property{AnimProp::Stroke, 1, kMaxStroke};
    return std::nullopt;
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
        const auto property = ParseProp(Take(line, ' '), commands[anim.target].kind);
        if (!property) return false;
        anim.prop = property->prop;
        return Number(line, anim.from, property->low, property->high) &&
               Number(line, anim.to, property->low, property->high) && ParseTiming(line, anim);
    }
    anim.prop = AnimProp::Orbit;
    return Point(line, anim.cx, anim.cy) &&
           Number(line, anim.orbit_r, 1, kScreenWidth) &&
           Number(line, anim.from, -3600, 3600) &&
           Number(line, anim.to, -3600, 3600) &&
           ParseTiming(line, anim);
}

// Both passes in Parse classify lines here, so the counted limits match what is parsed.
bool IsAnimation(std::string_view kind)
{
    return kind == "anim" || kind == "orbit";
}

}  // namespace

std::optional<Scene> Parse(std::string_view source)
{
    if (source.empty() || source.size() > kMaxBytes) return std::nullopt;
    // Size both buffers once.
    size_t commands = 0, animations = 0;
    auto lines = source;
    while (!lines.empty()) {
        auto line = Take(lines, '\n');
        if (line.empty()) return std::nullopt;
        if (IsAnimation(Take(line, ' '))) {
            if (++animations > kMaxAnimations) return std::nullopt;
        } else if (++commands > kMaxCommands) {
            return std::nullopt;
        }
    }
    Scene scene;
    scene.commands.reserve(commands);
    scene.animations.reserve(animations);
    while (!source.empty()) {
        std::string_view line = Take(source, '\n');
        const auto kind = Take(line, ' ');
        if (IsAnimation(kind)) {
            if (!ParseAnimation(kind, line, scene.commands, scene.animations.emplace_back())) return std::nullopt;
        } else {
            if (!ParseCommand(kind, line, scene.commands.emplace_back())) return std::nullopt;
        }
    }
    return scene;
}

}  // namespace stackchan::show
