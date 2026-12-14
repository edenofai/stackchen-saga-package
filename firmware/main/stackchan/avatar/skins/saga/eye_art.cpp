/* SPDX-License-Identifier: MIT */
#include "eye_art.h"
#include <algorithm>
#include <cmath>

namespace stackchan::avatar::eye {
using lipsync::Point;
namespace {

// Each contour begins at the outer corner, with positive x toward the nose.
// The start point is followed by three control points per cubic segment.
struct Contour {
    int segments;
    Point points[16];
};

// clang-format off
constexpr Contour kNeutral = {4, {
    {-16, 1},
    {-16, -9}, {-11, -17}, {-1, -17},
    {9, -18}, {16, -11}, {16, 0},
    {17, 10}, {10, 17}, {1, 17},
    {-10, 18}, {-16, 11}, {-16, 1},
}};
constexpr Contour kHappy = {5, {
    {-22, 4},
    {-22, -2}, {-15, -14}, {-5, -16},
    {6, -18}, {16, -9}, {19, 1},
    {20, 6}, {17, 8}, {14, 4},
    {7, -4}, {0, -10}, {-8, -6},
    {-15, -4}, {-20, 9}, {-22, 4},
}};
constexpr Contour kAngry = {4, {
    {-19, -12},
    {-19, -15}, {-12, -13}, {-3, -9},
    {5, -5}, {12, -1}, {18, 0},
    {18, 8}, {10, 13}, {1, 13},
    {-11, 13}, {-19, 4}, {-19, -12},
}};
constexpr Contour kSad = {4, {
    {-17, 3},
    {-16, -1}, {-7, 0}, {0, -6},
    {6, -11}, {9, -15}, {13, -14},
    {18, -11}, {18, 8}, {7, 15},
    {-5, 22}, {-20, 14}, {-17, 3},
}};
// Heavy lids that droop toward the outer corner.
constexpr Contour kTired = {4, {
    {-17, 13},
    {-13, 9.5}, {-6, 7.5}, {1, 7.2},
    {8, 7}, {13, 7}, {16, 9.5},
    {17.5, 12.5}, {10, 16.5}, {1, 16.5},
    {-8, 16.5}, {-15, 16}, {-17, 13},
}};
constexpr Contour kCurious = {4, {
    {-16, 0},
    {-16, -11}, {-10, -18}, {0, -18},
    {10, -18}, {16, -10}, {16, 0},
    {16, 11}, {9, 17}, {0, 17},
    {-10, 17}, {-16, 11}, {-16, 0},
}};
constexpr Contour kSquint = {4, {
    {-18, -1},
    {-16, -8}, {-9, -9}, {-1, -9},
    {8, -9}, {13, -8}, {17, -6},
    {18, 3}, {12, 12}, {2, 13},
    {-9, 14}, {-18, 8}, {-18, -1},
}};
constexpr Contour kHappyGesture = {5, {
    {-21, 3},
    {-20, -3}, {-14, -13}, {-5, -15},
    {5, -17}, {14, -9}, {17, -1},
    {19, 4}, {16, 6}, {13, 3},
    {6, -4}, {0, -11}, {-8, -9},
    {-15, -7}, {-19, 6}, {-21, 3},
}};
constexpr Contour kSadGesture = {4, {
    {-17, 3},
    {-16, -1}, {-7, 0}, {0, -6},
    {6, -11}, {9, -15}, {13, -14},
    {18, -11}, {18, 6}, {7, 11.5},
    {-5, 18}, {-20, 12}, {-17, 3},
}};
// Tired sinking: the upper lid comes down onto the lower one, which stays put.
constexpr Contour kTiredShut = {4, {
    {-17, 13},
    {-13, 14}, {-6, 14.5}, {1, 14.2},
    {8, 14}, {13, 13}, {16, 11.5},
    {17.5, 12.5}, {10, 16.5}, {1, 16.5},
    {-8, 16.5}, {-15, 16}, {-17, 13},
}};
// Asleep: a crescent that tapers evenly to both corners.
constexpr Contour kShut = {4, {
    {-17, 3},
    {-13, 7}, {-7, 9.5}, {0, 9.5},
    {7, 9.5}, {13, 7.5}, {16.5, 4},
    {15, 10}, {9, 14.5}, {0, 14.5},
    {-9, 14.5}, {-15, 10}, {-17, 3},
}};

// clang-format on

struct Look {
    const Contour& rest;
    const Contour& gesture;
    float spacing, level;
    float pupilX, pupilY, rx, ry;
};

const Look& LookFor(Emotion mood, bool left)
{
    static constexpr Look looks[] = {
        {kNeutral, kNeutral, 60, 99, 1.2f, 0, 10, 11.6f}, {kHappy, kHappyGesture, 55, 98, 1, -5, 7.2f, 5.8f},
        {kAngry, kAngry, 52, 102, 4.5f, 1, 6.1f, 7.6f},   {kSad, kSadGesture, 59, 101, 2.8f, 6.4f, 9.3f, 10.2f},
        {kSquint, kSquint, 60, 99, 0, 0, 6.8f, 6.9f},     {kTired, kShut, 59, 101, .5f, 9.5f, 7.2f, 6.2f},
        {kTired, kTiredShut, 59, 101, .5f, 9.5f, 7.2f, 6.2f},
    };
    static constexpr Look curious = {kCurious, kCurious, 59, 94, 0, 0, 8.3f, 9.1f};
    if (mood == Emotion::Doubt && !left) return curious;
    return looks[static_cast<int>(mood)];
}

constexpr float kPi = 3.14159265f;

bool Drowsy(Emotion mood)
{
    return mood == Emotion::Sleepy || mood == Emotion::Tired;
}

constexpr int kStepMs = 40;                                     // the eyes change at most 25 times a second
constexpr int kCloseMs = 80, kOpenMs = 120, kReleaseMs = 160;  // a blink: shut by 80 ms, open again by 280 ms
static_assert(kCloseMs <= kSwapMs && kSwapMs <= kOpenMs && kOpenMs + kReleaseMs == kCutMs);

int32_t Steps(uint32_t ms)
{
    const auto t = static_cast<int32_t>(ms);  // negative for a look whose animation has not started
    return t < 0 ? -1 : t / kStepMs * kStepMs;
}

float Ease(float t)
{
    t = std::clamp(t, 0.f, 1.f);
    return t * t * (3 - 2 * t);
}

float InverseEase(float y)
{
    return .5f - std::sin(std::asin(std::clamp(1 - 2 * y, -1.f, 1.f)) / 3);
}

float Pulse(float t, int close, int reopen, int release)
{
    return Ease(t / close) * (1 - Ease((t - reopen) / release));
}

int Byte(float unit)
{
    return static_cast<int>(unit * 255 + .5f);
}

// Neutral's blinks: the gap after each, and whether it is a double. Uneven gaps read as alive where a steady
// beat reads as a metronome. The pattern repeats every 84 s.
struct Blink {
    int gap;
    bool twice;
};
constexpr Blink kBlinks[] = {{3520, false}, {6480, true},  {6960, false}, {5960, false}, {4920, false}, {5400, false},
                             {4400, true},  {4880, false}, {3840, false}, {6800, false}, {3320, false}, {6280, false},
                             {5240, false}, {5760, true},  {4720, false}, {5240, false}};
constexpr int kTwiceMs    = 400;  // a double blink's second one starts this long after the first
constexpr int kBlinkCycle = [] {
    int sum = 0;
    for (const Blink& blink : kBlinks) sum += blink.gap;
    return sum;
}();
static_assert([] {
    for (const Blink& blink : kBlinks)
        if (blink.gap % kStepMs) return false;
    return kTwiceMs % kStepMs == 0;
}(), "blinks on whole frames all show the same frames");

float NeutralBlink(int32_t t)
{
    if (t < 5200) return 0;
    int phase = (t - 5200) % kBlinkCycle;
    for (const Blink& blink : kBlinks) {
        if (phase < blink.gap) {
            const float twice = blink.twice ? Pulse(phase - kTwiceMs, kCloseMs, kOpenMs, kReleaseMs) : 0;
            return std::max(Pulse(phase, kCloseMs, kOpenMs, kReleaseMs), twice);
        }
        phase -= blink.gap;
    }
    return 0;
}

// One pixel of antialiasing at the ellipse edge. Clip the pupil and catchlight together to the lid.
float Ellipse(float dx, float dy, float rx, float ry)
{
    const float x = dx / rx, y = dy / ry;
    return std::clamp(.5f + (1 - x * x - y * y) * std::min(rx, ry) * .5f, 0.f, 1.f);
}

struct Motion {
    float gesture = 0, blink = 0;
    bool wander = false;  // the look moves the pupils itself
    float gazeX = 0, gazeY = 0;
};

// Start at rest once both lids are closed. Reduce the time before converting to float for long standby sessions.
float Breath(int32_t elapsedMs)
{
    if (elapsedMs <= 1200) return 0;
    const auto phase = (elapsedMs - 1200) % 4200;
    return .5f * (1 - std::cos(2 * kPi * phase / 4200));
}

// What a look does by itself, t ms after it settled. Before that (t < 0) it rests.
Motion Own(Emotion mood, bool left, int32_t t)
{
    Motion m;
    if (mood == Emotion::Doubt) {
        // The pupils rest up and to the viewer's left, glance up, and come back. They blink as they set off.
        constexpr Point kAside = {-6.7f, -4.8f}, kUp = {-1.5f, -6.2f};
        const float phase = t < 0 ? 0 : t % 3600;
        const float k     = Ease((phase - 1400) / 400) * (1 - Ease((phase - 2800) / 400));
        m.wander          = true;
        m.gazeX           = kAside.x + k * (kUp.x - kAside.x);
        m.gazeY           = kAside.y + k * (kUp.y - kAside.y);
        m.blink           = t < 0 ? 0 : Pulse(phase - 1400, kCloseMs, kOpenMs, kReleaseMs);
        return m;
    }
    if (t < 0) return m;
    const float lag = left ? 0 : 115;  // the far lid trails
    switch (mood) {
        case Emotion::Neutral:
            m.blink = NeutralBlink(t);
            break;
        case Emotion::Happy:
            m.gesture = Pulse(t, 180, 255, 340);
            break;
        case Emotion::Sad: {
            const float dt   = std::max(0.f, t - (left ? 0.f : 35.f));
            const float wave = std::sin(3.14159265f * dt / 245);
            m.gesture        = wave * wave * (1 - Ease((dt - 110) / 570));
            break;
        }
        case Emotion::Tired:  // one slow blink; then every 7 s the lids sink most of the way and catch themselves
            m.gesture = t < 5000 ? Pulse(t - lag, 620, 850, 530) : .62f * Pulse((t - 5000) % 7000 - lag, 1400, 1650, 220);
            break;
        case Emotion::Sleepy:  // the lids sink shut, then swell and settle with each breath
            m.gesture = Ease((t - lag) / 900) - .16f * Breath(t);
            break;
        default:
            break;
    }
    return m;
}

Point Place(Emotion mood, bool left)
{
    const Look& look = LookFor(mood, left);
    return {160 + (left ? -look.spacing : look.spacing) * kScale,
            120 + (look.level - 120) * kScale + (Drowsy(mood) && left ? 1 : 0)};
}

}  // namespace

float SleepLift(int32_t elapsedMs)
{
    return 8.f * Breath(elapsedMs);
}

Timeline Settled(Emotion emotion, bool left, uint32_t start)
{
    return {emotion, emotion, start, start - kCutMs, Place(emotion, left)};
}

Timeline Change(const Timeline& line, Emotion emotion, bool left, uint32_t now)
{
    const bool swapped = Steps(now - line.cutStart) >= kSwapMs;
    const Frame shown  = Sample(line, left, now);
    // Start the close as far along as the lids already are. Round up so they never open first.
    const float closed     = kCloseMs * InverseEase(shown.blink / 255.f) / kStepMs;
    const uint32_t closing = static_cast<uint32_t>(std::ceil(closed - .01f)) * kStepMs;
    return {shown.emotion, emotion, swapped ? line.cutStart + kCutMs : line.fromStart, now - closing,
            Center(line, left, now)};
}

Frame Sample(const Timeline& line, bool left, uint32_t now, int weight, float gazeX, float gazeY)
{
    const int32_t since = Steps(now - line.cutStart);
    Emotion mood        = line.to;
    int32_t t           = since - kCutMs;
    float cut           = 0;
    if (since < kCutMs) {
        cut = Pulse(since, kCloseMs, kOpenMs, kReleaseMs);
        if (since < kSwapMs) {
            mood = line.from;
            t    = Steps(now - line.fromStart);
        }
    }
    const Motion own  = Own(mood, left, t);
    const float blink = std::max({cut, own.blink, 1.f - std::clamp(weight, 0, 100) / 100.f});
    return {mood,   left, Byte(own.gesture), Byte(blink), own.wander ? own.gazeX : gazeX,
            own.wander ? own.gazeY : gazeY};
}

Point Center(const Timeline& line, bool left, uint32_t now)
{
    const Point to = Place(line.to, left);
    const auto since = Steps(now - line.cutStart);
    const float k    = Ease(static_cast<float>(since) / kCutMs);
    const float lift = line.to == Emotion::Sleepy ? SleepLift(since - kCutMs) : 0;
    return {line.place.x + k * (to.x - line.place.x), line.place.y + k * (to.y - line.place.y) - lift};
}

lipsync::Box Draw(const Frame& frame, uint8_t* pixels, int stride)
{
    const Look& look    = LookFor(frame.emotion, frame.left);
    const bool drowsy   = Drowsy(frame.emotion);
    const float gesture = frame.gesture / 255.f, blink = frame.blink / 255.f;
    const float scale  = frame.emotion == Emotion::Sad ? .90f : 1.f;
    const float sx     = (frame.left ? scale : -scale) * kScale;
    const float sy     = (drowsy && frame.left ? .90f : scale) * kScale;
    const float lift   = (frame.emotion == Emotion::Happy ? -2.5f * gesture : 0) * kScale;
    const float origin = kTile / 2;

    Point knots[16];
    for (int i = 0; i <= 3 * look.rest.segments; ++i) {
        const Point& a = look.rest.points[i];
        const Point& b = look.gesture.points[i];
        knots[i]       = {a.x + gesture * (b.x - a.x), a.y + gesture * (b.y - a.y)};
    }
    constexpr int steps = 7;
    Point outline[5 * steps];
    int count = 0;
    for (int seg = 0; seg < look.rest.segments; ++seg) {
        const Point* p = &knots[seg * 3];
        for (int i = 0; i < steps; ++i) {
            const float t = static_cast<float>(i) / steps, s = 1 - t;
            const float a = s * s * s, b = 3 * s * s * t, c = 3 * s * t * t, d = t * t * t;
            const float x = a * p[0].x + b * p[1].x + c * p[2].x + d * p[3].x;
            float y       = a * p[0].y + b * p[1].y + c * p[2].y + d * p[3].y;
            // A normal blink finishes as a slim curved lid and reopens to this emotion's contour.
            y += blink * (6.f - .008f * x * x - .91f * y);
            outline[count++] = {origin + sx * x, origin + sy * y + lift};
        }
    }
    const auto box = lipsync::Fill(outline, count, pixels, stride, kTile);
    if (frame.emotion == Emotion::Happy) return box;  // clean ^ ^ arcs: a pupil would nick their tops
    const float travel = drowsy ? -4 : 0;
    const float px     = origin + sx * look.pupilX + frame.gazeX * kScale;
    const float py     = origin + sy * (look.pupilY + travel * gesture) + lift + frame.gazeY * kScale;
    const float rx = scale * look.rx * kScale, ry = sy * look.ry;
    const float glint = scale * (drowsy ? 1.35f : 1.9f) * kScale;
    // Asleep, the pupil goes as the lids sink, before they are low enough for a breath to bring it back.
    // Elsewhere a gesture never closes the lids, so only a blink hides it.
    const float visibility = frame.emotion == Emotion::Sleepy ? 1 - Ease((std::max(blink, gesture) - .5f) / .3f)
                                                              : 1 - Ease((blink - .7f) / .3f);
    if (visibility > 0) {
        for (int y = box.top; y < box.bottom; ++y) {
            for (int x = box.left; x < box.right; ++x) {
                auto& alpha    = pixels[y * stride + x];
                const float dx = x + .5f - px, dy = y + .5f - py;
                if (!alpha || std::abs(dx) > rx + 1 || std::abs(dy) > ry + 1) continue;
                const float pupil = Ellipse(dx, dy, rx, ry);
                const float light = Ellipse(dx + .34f * rx, dy + .35f * ry, glint, glint);
                alpha             = static_cast<uint8_t>(alpha * (1 - visibility * pupil * (1 - light)) + .5f);
            }
        }
    }
    return box;
}

}  // namespace stackchan::avatar::eye
