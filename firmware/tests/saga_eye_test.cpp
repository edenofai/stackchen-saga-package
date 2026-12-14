/* SPDX-License-Identifier: MIT */
#include <stackchan/avatar/skins/saga/eye_art.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <set>

using namespace stackchan::avatar;
using namespace stackchan::avatar::eye;

namespace {

void Check(bool ok, const char* label)
{
    if (!ok) {
        std::cerr << label << '\n';
        std::exit(1);
    }
}

using Image = std::array<uint8_t, kTile * kTile>;

Image Render(const Frame& frame)
{
    Image image{};
    const auto box = Draw(frame, image.data(), kTile);
    Check(box.left > 0 && box.top > 0 && box.right < kTile && box.bottom < kTile, "eye clipped by its tile");
    Check(std::count_if(image.begin(), image.end(), [](int a) { return a > 100; }) > 30, "empty eye");
    return image;
}

constexpr Emotion kAll[] = {Emotion::Neutral, Emotion::Happy,  Emotion::Angry, Emotion::Sad,
                            Emotion::Doubt,   Emotion::Sleepy, Emotion::Tired};

// A look that has rested since 0 ms, sampled at ms.
Frame At(Emotion mood, bool left, uint32_t ms, int weight = 100, float gazeX = 0, float gazeY = 0)
{
    return Sample(Settled(mood, left, 0), left, ms, weight, gazeX, gazeY);
}

// Check that sleep starts immediately and all other changes glide into place.
struct Watch {
    bool left;
    Timeline line;
    Frame frame;
    stackchan::lipsync::Point center;

    Watch(Emotion mood, bool left, uint32_t now)
        : left(left), line(Settled(mood, left, 0)), frame(Sample(line, left, now)), center(Center(line, left, now))
    {
    }

    void change(Emotion mood, uint32_t now)
    {
        line = Change(line, mood, left, now);
        if (mood == Emotion::Sleepy) {
            frame           = Sample(line, left, now);
            center          = Center(line, left, now);
            const auto rest = Center(Settled(mood, left, now), left, now);
            Check(frame == At(mood, left, 0) && frame.blink == 0 && frame.gesture == 255,
                  "first sleeping frame has closed lids without a blink");
            Check(center.x == rest.x && center.y == rest.y, "sleep starts at its resting position");
            return;
        }
        step(now);
    }

    void step(uint32_t now)
    {
        const Frame next = Sample(line, left, now);
        const auto at    = Center(line, left, now);
        Check(next.emotion == frame.emotion || (next.blink == 255 && frame.blink == 255),
              "looks swap only while the lids are shut");
        Check(std::abs(next.blink - frame.blink) <= 128, "lids move at most halfway in a step");
        Check(std::hypot(at.x - center.x, at.y - center.y) <= 3, "eyes glide to their new place");
        frame  = next;
        center = at;
    }
};

void TestChanges()
{
    for (auto from : kAll) {
        for (auto to : kAll) {
            if (from == to) continue;
            for (bool left : {false, true}) {
                // The from-look mid-blink or mid-glance must close from where its lids are.
                for (uint32_t at : {3000u, 1440u, 1560u, 3280u, 5240u, 5360u}) {
                    Watch eye(from, left, at);
                    eye.change(to, at);
                    for (uint32_t now = at + 40; now <= at + 600; now += 40) eye.step(now);
                    Check(eye.frame.emotion == to, "the new look shows");
                    const uint32_t open = eye.line.cutStart + kCutMs;
                    const auto settled  = Settled(to, left, open);
                    for (uint32_t now : {open, open + 1000})
                        Check(Sample(eye.line, left, now) == Sample(settled, left, now) &&
                                  Center(eye.line, left, now).x == Center(settled, left, now).x,
                              "the new look starts its own animation, in its own place, once open");
                }
                // A third look interrupts at every point of the change.
                for (auto next : kAll) {
                    for (uint32_t after = 0; after <= kCutMs; after += 40) {
                        Watch eye(from, left, 3000);
                        eye.change(to, 3000);
                        for (uint32_t now = 3040; now <= 3000 + after; now += 40) eye.step(now);
                        const int shut = eye.frame.blink;
                        if (next != to) eye.change(next, 3000 + after);
                        if (next != Emotion::Sleepy)
                            Check(eye.frame.blink >= shut, "an interrupted change never reopens the lids first");
                        for (uint32_t now = 3040 + after; now <= 3600 + after; now += 40) eye.step(now);
                    }
                }
            }
        }
    }
}

void TestSleepBreathing()
{
    Check(SleepLift(0) == 0 && SleepLift(40) > 0, "breathing starts immediately");
    Check(SleepLift(2100) == 8 && SleepLift(4200) == 0, "one breath rises eight pixels and settles");
    for (bool left : {true, false}) {
        const auto asleep = Change(Settled(Emotion::Neutral, left, 0), Emotion::Sleepy, left, 0);
        const auto base   = Center(asleep, left, 0);
        for (uint32_t t = 0; t <= 4200; t += 40) {
            Check(Sample(asleep, left, t) == At(Emotion::Sleepy, left, t), "no sleep entry animation");
            const auto at = Center(asleep, left, t);
            Check(at.x == base.x && std::abs(base.y - at.y - SleepLift(t)) < .001f, "eyes follow the mouth lift");
            Check(std::abs(at.y - Center(asleep, left, t + 40).y) < .25f, "gentle movement");
            Check(at.y == Center(asleep, left, t + 4200).y, "steady breathing cycle");
            const auto waking = Change(asleep, Emotion::Tired, left, t);
            Check(Center(waking, left, t).y == at.y, "wake from the current breath without jumping");
            Check(Center(waking, left, t + kCutMs).y == Center(Settled(Emotion::Tired, left, 0), left, 0).y,
                  "the tired face returns to its normal height");
        }
    }
}

}  // namespace

int main()
{
    std::set<Image> resting;
    for (auto mood : kAll) {
        resting.insert(Render(At(mood, true, 3000)));
        if (mood != Emotion::Doubt && mood != Emotion::Sleepy)
            Check(At(mood, true, 1800) == At(mood, true, 3000), "entry gesture must settle");
        for (uint32_t ms = 0; ms <= 6800; ms += 40) {
            Render(At(mood, false, ms));
            Render(At(mood, true, ms));
        }
    }
    Check(resting.size() == 7, "all seven poses must be distinct without the mouth");
    const auto happy = At(Emotion::Happy, true, 200);
    Check(happy.gesture == 255 && Render(happy) != Render(At(Emotion::Happy, true, 0)), "smiling squint");
    const auto left = At(Emotion::Tired, true, 320), right = At(Emotion::Tired, false, 320);
    Check(left.gesture > right.gesture && right.gesture > 0, "tired eyelids stagger");
    const auto sad = At(Emotion::Sad, true, 120);
    Check(sad.gesture > At(Emotion::Sad, true, 360).gesture && sad.gesture > At(Emotion::Sad, false, 120).gesture,
          "quiver decays and the far lid trails");
    const auto still = Render(At(Emotion::Sad, true, 0)), quiver = Render(sad);
    Check(still != quiver && std::equal(still.begin(), still.begin() + kTile * 15, quiver.begin(),
                                         [](int a, int b) { return std::abs(a - b) <= 20; }),
          "sad lower lid quivers, top of eye stays still");
    for (bool leftEye : {false, true}) {
        const auto open = At(Emotion::Neutral, leftEye, 0);
        // The first gaps are 3.52 s and 6.48 s, the second blink is a double, and the pattern repeats after 83.72 s.
        for (uint32_t onset : {5200u, 8720u, 15200u, 88920u, 92440u}) {
            Check(At(Emotion::Neutral, leftEye, onset) == open, "neutral starts each blink open");
            Check(At(Emotion::Neutral, leftEye, onset + 40).blink > 0 &&
                      At(Emotion::Neutral, leftEye, onset + 80).blink == 255,
                  "neutral blink eases shut");
            Check(At(Emotion::Neutral, leftEye, onset + 280) == open, "neutral blink reopens");
        }
        for (uint32_t ms = 9000; ms < 15200; ms += 40) {
            const bool second = ms > 9120 && ms < 9400;  // the double's second blink, 400 ms after the first
            Check((At(Emotion::Neutral, leftEye, ms).blink > 0) == second, "a double blink, then a long gap");
        }
        for (auto mood : {Emotion::Happy, Emotion::Angry, Emotion::Sad, Emotion::Tired}) {
            const auto rest = At(mood, leftEye, 1520);
            for (uint32_t ms = 1520; ms < 5000; ms += 40)
                Check(At(mood, leftEye, ms) == rest, "non-neutral eyes hold after entry");
        }
        // Every 7 s tired lids sink most of the way, never far enough to hide the pupils, and catch themselves.
        int deepest = 0;
        for (uint32_t ms = 5000; ms < 12000; ms += 40) {
            const auto nod = At(Emotion::Tired, leftEye, ms);
            deepest        = std::max(deepest, nod.gesture);
            Check(nod.blink == 0 && At(Emotion::Tired, leftEye, ms + 7000) == nod, "tired nods repeat");
        }
        Check(deepest > 150 && deepest < 170 && At(Emotion::Tired, leftEye, 8000) == At(Emotion::Tired, leftEye, 3000),
              "a tired nod sinks and recovers");
        // Asleep, the shut lids look exactly as they would with the pupil moved far out of the tile, through a breath.
        Check(At(Emotion::Sleepy, leftEye, 0).gesture == 255, "asleep lids start shut");
        int lowest = 255;
        for (uint32_t ms = 0; ms <= 4200; ms += 40) {
            auto lidsAlone = At(Emotion::Sleepy, leftEye, ms);
            lowest         = std::min(lowest, lidsAlone.gesture);
            lidsAlone.gazeX = 100;
            Check(Render(At(Emotion::Sleepy, leftEye, ms)) == Render(lidsAlone), "asleep lids hide the pupil");
        }
        Check(lowest < 220 && At(Emotion::Sleepy, leftEye, 4200) == At(Emotion::Sleepy, leftEye, 0),
              "asleep lids breathe every 4.2 s");
        Check(Render(At(Emotion::Tired, leftEye, 3000)) != Render(At(Emotion::Tired, leftEye, 3000, 100, 100, 0)),
              "tired eyes show their pupils");
        const auto thinking = At(Emotion::Doubt, leftEye, 0);
        Check(At(Emotion::Doubt, leftEye, 0, 100, 4, 4) == thinking, "thinking ignores the idle gaze");
        Check(At(Emotion::Doubt, leftEye, 2000).gazeX > thinking.gazeX + 4, "thinking pupils glance up");
        Check(At(Emotion::Doubt, leftEye, 1480).blink == 255, "thinking blinks as the pupils set off");
        Check(At(Emotion::Doubt, leftEye, 3600) == thinking, "thinking pupils come back");
        const auto im = Render(thinking);
        // Both dark pupils are in the upper-left quadrant, including the mirrored right eye.
        Check(im[(kTile / 2 - 4) * kTile + kTile / 2 - 6] < 10 && im[(kTile / 2 + 3) * kTile + kTile / 2 + 6] > 230,
              "thinking pupil direction");
    }
    Check(Render(At(Emotion::Neutral, true, 0, 100, 3, -2)) != Render(At(Emotion::Neutral, true, 0)),
          "ordinary gaze moves the pupil");
    TestChanges();
    TestSleepBreathing();
}
