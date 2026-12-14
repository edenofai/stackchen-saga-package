/* SPDX-License-Identifier: MIT */
#pragma once

#include "../../avatar/elements/emotion.h"
#include <stackchan/lipsync/face.h>

namespace stackchan::avatar::eye {

constexpr float kScale = 1.2f;  // the whole face's size, about the screen's centre: eyes, mouth and decorators
constexpr int kTile    = 56;    // an eye reaches 27 pixels from its centre at this scale

// A change of emotion shuts the lids on the old look, swaps looks while they are shut, and reopens on the new one,
// so no outline ever jumps. The new look's own animation starts once the lids are open.
constexpr int kSwapMs = 100, kCutMs = 280;

// One eye's looks, in milliseconds on a single clock.
struct Timeline {
    Emotion from, to;
    uint32_t fromStart;    // when from's own animation began
    uint32_t cutStart;     // when the change to `to` began
    lipsync::Point place;  // the eye's centre when the change began; it glides from here to `to`'s place
};

struct Frame {
    Emotion emotion;  // the look being drawn
    bool left;
    int gesture, blink;  // 0..255
    float gazeX, gazeY;  // pupil offset, in pixels before the face is scaled

    bool operator==(const Frame& other) const
    {
        return emotion == other.emotion && left == other.left && gesture == other.gesture && blink == other.blink &&
               gazeX == other.gazeX && gazeY == other.gazeY;
    }
};

// Resting on emotion, whose own animation starts at start.
Timeline Settled(Emotion emotion, bool left, uint32_t start);
// The timeline after emotion is asked for at now. Lids that are already partly shut close on from there.
Timeline Change(const Timeline& line, Emotion emotion, bool left, uint32_t now);

// weight 0 shuts the lids. The gaze moves the pupils, except while thinking: then they wander on their own.
Frame Sample(const Timeline& line, bool left, uint32_t now, int weight = 100, float gazeX = 0, float gazeY = 0);
// The eye's centre on the 320 x 240 screen.
lipsync::Point Center(const Timeline& line, bool left, uint32_t now);
// Upward movement of the sleeping face in LCD pixels. Time starts when the blink cut finishes.
float SleepLift(int32_t elapsedMs);
// Clear the previous footprint before drawing into the tile.
lipsync::Box Draw(const Frame& frame, uint8_t* pixels, int stride);

}  // namespace stackchan::avatar::eye
