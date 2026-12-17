// SPDX-License-Identifier: MIT
#include "scene.h"
#include <algorithm>
#include <charconv>

namespace stackchan::show {
namespace {

constexpr int kScreenWidth = 320;
constexpr int kScreenHeight = 240;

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

bool ParseCommand(std::string_view line, Command& cmd)
{
    const auto kind = Take(line, ' ');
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
        if (!Number(line, cmd.radius, 1, 160)) return false;
        if (cmd.kind == Kind::Ring && !Number(line, cmd.stroke, 1, 16)) return false;
    } else if (kind == "line") {
        cmd.kind = Kind::Line;
        if (!Point(line, cmd.x2, cmd.y2) || !Number(line, cmd.stroke, 1, 16)) return false;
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

}  // namespace

std::optional<Scene> Parse(std::string_view source)
{
    if (source.empty() || source.size() > kMaxBytes) return std::nullopt;
    const size_t count = std::count(source.begin(), source.end(), '\n') + (source.back() != '\n');
    if (count > kMaxCommands) return std::nullopt;
    Scene scene;
    scene.reserve(count);
    while (!source.empty()) {
        if (!ParseCommand(Take(source, '\n'), scene.emplace_back())) return std::nullopt;
    }
    return scene;
}

}  // namespace stackchan::show
