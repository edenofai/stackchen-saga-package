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
constexpr size_t kMaxAnimations = 32;
constexpr int kScreenWidth = 320;
constexpr int kScreenHeight = 240;
constexpr int kMaxRadius = 160;
constexpr int kMaxStroke = 16;
constexpr int kMinAnimMs = 50;
constexpr int kMaxAnimMs = 30000;

enum class Kind { Rect, Circle, Ring, Line, Label };
enum class AnimProp { X, Y, W, H, Radius, Stroke, X2, Y2, Orbit };
enum class AnimEase { Linear, EaseIn, EaseOut, EaseInOut, Overshoot, Bounce };
enum class AnimMode { Once, Loop, PingPong };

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

struct Animation {
    size_t target = 0;
    AnimProp prop = AnimProp::X;
    int from = 0, to = 0;
    int duration_ms = 0, delay_ms = 0;
    AnimEase ease = AnimEase::EaseInOut;
    AnimMode mode = AnimMode::Once;
    int cx = 0, cy = 0, orbit_r = 0;
};

struct Scene {
    std::vector<Command> commands;
    std::vector<Animation> animations;
};

// Shape lines are "kind RRGGBB x y ..." with label text last, so spaces are literal.
// Animation lines are "anim idx prop from to ms ease mode delay" or
// "orbit idx cx cy r from_deg to_deg ms ease mode delay".
// Validate the entire scene before acquiring the display lock or replacing the old one.
std::optional<Scene> Parse(std::string_view source);

}  // namespace stackchan::show
