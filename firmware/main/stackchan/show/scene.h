// SPDX-License-Identifier: MIT
#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace stackchan::show {

constexpr size_t kMaxBytes = 4096;
constexpr size_t kMaxCommands = 64;

enum class Kind { Rect, Circle, Ring, Line, Label };

struct Command {
    Kind kind;
    uint32_t color;
    int x, y;
    int width = 0, height = 0;
    int radius = 0, stroke = 0;
    int x2 = 0, y2 = 0;
    int font_size = 0;
    std::string text;
};

using Scene = std::vector<Command>;

// Each line is "kind RRGGBB x y ..." with label text last, so spaces are literal.
// Validate the entire scene before acquiring the display lock or replacing the old one.
std::optional<Scene> Parse(std::string_view source);

}  // namespace stackchan::show
