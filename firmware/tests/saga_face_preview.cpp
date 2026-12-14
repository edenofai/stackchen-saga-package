/* Render a 320 x 240 frame of the Saga face with the firmware rasterizer.
 * Usage: saga_face_preview [FROM:]TO elapsed_ms > frame.pgm
 * TO alone has rested since 0 ms. FROM:TO rested on FROM, then changed to TO at 3000 ms; elapsed_ms counts from
 * that change. Sleep takes its resting pose immediately.
 * SPDX-License-Identifier: MIT
 */
#include <stackchan/avatar/skins/saga/eye_art.h>
#include <algorithm>
#include <array>
#include <charconv>
#include <cstdio>
#include <string_view>

using namespace stackchan::avatar;
using namespace stackchan::lipsync;

namespace {

constexpr std::array<std::string_view, 7> kNames{"neutral", "happy",  "angry", "sad",
                                                 "thinking", "sleepy", "tired"};  // avatar::Emotion's order

bool Parse(std::string_view name, Emotion& emotion)
{
    const auto found = std::find(kNames.begin(), kNames.end(), name);
    emotion          = static_cast<Emotion>(found - kNames.begin());
    return found != kNames.end();
}

}  // namespace

int main(int argc, char** argv)
{
    if (argc != 3) return 1;
    const std::string_view looks = argv[1], time = argv[2];
    const auto colon             = looks.find(':');
    const bool change            = colon != std::string_view::npos;
    Emotion from, to;
    if (!Parse(looks.substr(0, change ? colon : looks.size()), from)) return 1;
    if (!(change ? Parse(looks.substr(colon + 1), to) : Parse(looks, to))) return 1;
    uint32_t elapsed;
    const auto parsed = std::from_chars(time.data(), time.data() + time.size(), elapsed);
    if (parsed.ec != std::errc{} || parsed.ptr != time.data() + time.size()) return 1;

    constexpr uint32_t kChangeAt = 3000;
    const uint32_t now           = change ? kChangeAt + elapsed : elapsed;
    std::array<uint8_t, 320 * 240> screen{};
    for (bool left : {true, false}) {
        auto line = eye::Settled(from, left, 0);
        if (change) line = eye::Change(line, to, left, kChangeAt);
        const auto frame  = eye::Sample(line, left, now);
        const auto center = eye::Center(line, left, now);
        std::array<uint8_t, eye::kTile * eye::kTile> tile{};
        eye::Draw(frame, tile.data(), eye::kTile);
        const int x = static_cast<int>(center.x) - eye::kTile / 2;
        const int y = static_cast<int>(center.y) - eye::kTile / 2;
        for (int row = 0; row < eye::kTile; ++row)
            std::copy_n(tile.data() + row * eye::kTile, eye::kTile, screen.data() + (y + row) * 320 + x);
    }
    const auto goal = [](Emotion mood, int32_t ms) {
        auto pose = MouthGoal(Viseme::Rest, static_cast<Mood>(mood));
        if (mood == Emotion::Sleepy) pose.y -= eye::SleepLift(ms) / eye::kScale;
        return pose;
    };
    const bool ease = change && to != Emotion::Sleepy;
    MouthMotion mouth(ease ? goal(from, kChangeAt) : goal(to, elapsed));
    for (uint32_t ms = 0; ease && ms < elapsed; ms += 40)
        mouth.step(MouthGoal(Viseme::Rest, static_cast<Mood>(to)), MouthMotion::kRest, false, .04f);
    const MouthPose pose = mouth.pose();
    Point points[kMouthPoints];
    MouthOutline(pose, {160, 120 + 26 * eye::kScale}, points, eye::kScale);
    Fill(points, kMouthPoints, screen.data(), 320, 240);
    std::printf("P5\n320 240\n255\n");
    return std::fwrite(screen.data(), 1, screen.size(), stdout) == screen.size() ? 0 : 1;
}
