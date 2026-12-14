/*
 * SPDX-License-Identifier: MIT
 */
#include "saga.h"
#include "../../decorators/decorators.h"
#include <esp_timer.h>
#include <algorithm>
#include <cmath>
#include <cstring>

using namespace uitk;
using namespace uitk::lvgl_cpp;
using namespace stackchan::avatar;
using namespace stackchan::lipsync;

namespace {

const lv_color_t kAmber = lv_color_hex(0xFFC24A);
const lv_color_t kBlack = lv_color_black();
// Warm accents for the stock decorators: the heart stands out; the blush stays darker than the face's lines.
const lv_color_t kEmber = lv_color_hex(0xFF7A2E);
const lv_color_t kRust  = lv_color_hex(0xA8461C);

constexpr int kFaceWidth = 320, kFaceHeight = 240;

constexpr int kReach = 16;  // pixels a feature moves at position 100

// Mouth: its picture, and where the middle of a neutral mouth sits in it, 26 art pixels below the screen's centre.
// The picture holds every pose in every mood, tilted 10 degrees either way.
constexpr int kMouthLeft = 96, kMouthTop = 116, kMouthWidth = 128, kMouthHeight = 72;
constexpr Point kMouthCentre = {160 - kMouthLeft, 120 + 26 * eye::kScale - kMouthTop};

constexpr int kOpenWeight = 30;      // without poses, a mouth this heavy is open
constexpr float kMaxTilt  = 10;

bool Moved(const MouthPose& a, const MouthPose& b)
{
    const auto apart = [&](float MouthPose::* part, float by) { return std::abs(a.*part - b.*part) >= by; };
    return apart(&MouthPose::width, 0.25f) || apart(&MouthPose::height, 0.25f) || apart(&MouthPose::bend, 0.25f) ||
           apart(&MouthPose::x, 0.25f) || apart(&MouthPose::y, 0.25f) || apart(&MouthPose::tilt, 0.25f) ||
           apart(&MouthPose::shoulder, 0.01f) || apart(&MouthPose::taper, 0.01f);
}

}  // namespace

/* -------------------------------------------------------------------------- */
/*                                   Avatar                                   */
/* -------------------------------------------------------------------------- */
void SagaAvatar::init(lv_obj_t* parent, const lv_font_t* font)
{
    _pannel = std::make_unique<Container>(parent);
    _pannel->align(LV_ALIGN_CENTER, 0, 0);
    _pannel->setSize(kFaceWidth, kFaceHeight);
    _pannel->setRadius(0);
    _pannel->setBorderWidth(0);
    _pannel->setBgColor(kBlack);
    _pannel->removeFlag(LV_OBJ_FLAG_SCROLLABLE);

    const uint32_t now = esp_timer_get_time() / 1000;

    _key_elements.leftEye      = std::make_unique<SagaEye>(_pannel->get(), true, now);
    _key_elements.rightEye     = std::make_unique<SagaEye>(_pannel->get(), false, now);
    _key_elements.mouth        = std::make_unique<SagaMouth>(_pannel->get());
    _key_elements.speechBubble = std::make_unique<DefaultSpeechBubble>(_pannel->get(), kAmber, kBlack, font);
}

void SagaAvatar::setEmotion(const Emotion& emotion)
{
    if (getEmotion() == Emotion::Neutral && emotion != Emotion::Neutral) {
        // A neutral idle glance can still be held when the new expression arrives.
        leftEye().setPosition({0, 0});
        rightEye().setPosition({0, 0});
        mouth().setPosition({0, 0});
        mouth().setRotation(0);
    }
    Avatar::setEmotion(emotion);
}

// Places are from the screen's centre, fitted to the neutral eyes at (±72, -25).
void SagaAvatar::dress(Decorator& decorator)
{
    if (auto* heart = dynamic_cast<HeartDecorator*>(&decorator)) {
        heart->setColor(kEmber);
        heart->setPosition(110, -70);  // above and outside the right eye
    } else if (auto* blush = dynamic_cast<ShyDecorator*>(&decorator)) {
        blush->setColor(kRust);
        blush->setPlace(89, 14);  // below and outside each eye, clear of the smile
    } else if (auto* dizzy = dynamic_cast<DizzyDecorator*>(&decorator)) {
        dizzy->setColor(kAmber);
        dizzy->setPlace(72, -25);  // over the eyes, which hide while it spins
    }
}

Container* SagaAvatar::getPanel() const
{
    return _pannel.get();
}

/* -------------------------------------------------------------------------- */
/*                                    Layer                                   */
/* -------------------------------------------------------------------------- */
SagaLayer::SagaLayer(lv_obj_t* parent, int left, int top, int width, int height)
{
    // Placed from the middle of the face, as the stock features are, so the panel's padding does not matter.
    _x = left + width / 2 - kFaceWidth / 2;
    _y = top + height / 2 - kFaceHeight / 2;

    _buffer = lv_draw_buf_create(width, height, LV_COLOR_FORMAT_A8, LV_STRIDE_AUTO);
    LV_ASSERT_MALLOC(_buffer);
    lv_draw_buf_clear(_buffer, nullptr);

    _canvas = lv_canvas_create(parent);
    lv_canvas_set_draw_buf(_canvas, _buffer);
    lv_obj_set_style_image_recolor(_canvas, kAmber, 0);
    lv_obj_set_style_image_recolor_opa(_canvas, LV_OPA_COVER, 0);
    lv_obj_set_style_transform_pivot_x(_canvas, width / 2, 0);
    lv_obj_set_style_transform_pivot_y(_canvas, height / 2, 0);
    lv_obj_align(_canvas, LV_ALIGN_CENTER, _x, _y);
}

SagaLayer::~SagaLayer()
{
    // The panel takes its children with it when it goes first.
    if (lv_obj_is_valid(_canvas)) {
        lv_obj_delete(_canvas);
    }
    lv_draw_buf_destroy(_buffer);
}

uint8_t* SagaLayer::pixels() const
{
    return _buffer->data;
}

int SagaLayer::stride() const
{
    return static_cast<int>(_buffer->header.stride);
}

void SagaLayer::clear(const Box& box)
{
    for (int y = box.top; y < box.bottom && box.right > box.left; y++) {
        std::memset(pixels() + y * stride() + box.left, 0, box.right - box.left);
    }
}

void SagaLayer::redraw(const Box& box)
{
    if (box.right <= box.left || box.bottom <= box.top) {
        return;
    }
    lv_area_t at;
    lv_obj_get_coords(_canvas, &at);
    const lv_area_t area = {at.x1 + box.left, at.y1 + box.top, at.x1 + box.right - 1, at.y1 + box.bottom - 1};
    lv_obj_invalidate_area(_canvas, &area);
}

void SagaLayer::move(int x, int y)
{
    lv_obj_set_pos(_canvas, _x + x, _y + y);
}

void SagaLayer::setTransform(int scale, int rotation)
{
    lv_obj_set_style_transform_scale_x(_canvas, scale, 0);
    lv_obj_set_style_transform_scale_y(_canvas, scale, 0);
    lv_obj_set_style_transform_rotation(_canvas, rotation, 0);
}

void SagaLayer::setHidden(bool hidden)
{
    if (hidden == lv_obj_has_flag(_canvas, LV_OBJ_FLAG_HIDDEN)) {
        return;
    }
    if (hidden) {
        lv_obj_add_flag(_canvas, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_remove_flag(_canvas, LV_OBJ_FLAG_HIDDEN);
    }
}

/* -------------------------------------------------------------------------- */
/*                                    Mouth                                   */
/* -------------------------------------------------------------------------- */
SagaMouth::SagaMouth(lv_obj_t* parent)
    : _layer(parent, kMouthLeft, kMouthTop, kMouthWidth, kMouthHeight),
      _motion(MouthGoal(Viseme::Rest, Mood::Neutral))
{
    draw(_motion.pose());
}

void SagaMouth::setPosition(const Vector2i& position)
{
    Element::setPosition(position);
    _layer.move(map_range(_position.x, -100, 100, -kReach, kReach),
                map_range(_position.y, -100, 100, -kReach, kReach));
}

void SagaMouth::setRotation(int rotation)
{
    Element::setRotation(rotation);
    // Tenths of a degree, given either as -30 or as 3570.
    int turn = rotation % 3600;
    if (turn > 1800) turn -= 3600;
    if (turn < -1800) turn += 3600;
    _tilt = std::clamp(turn / 10.0f, -kMaxTilt, kMaxTilt);
}

void SagaMouth::setEmotion(const Emotion& emotion)
{
    if (getIgnoreEmotion() || _mood == static_cast<Mood>(emotion)) {
        return;
    }
    _mood = static_cast<Mood>(emotion);
    if (_mood == Mood::Sleepy) {
        _sleep_start_ms = static_cast<uint32_t>(esp_timer_get_time() / 1000);
        _motion         = MouthMotion(MouthGoal(Viseme::Rest, _mood));
        draw(_motion.pose());
    }
}

void SagaMouth::setVisible(bool visible)
{
    Element::setVisible(visible);
    _layer.setHidden(!visible);
}

void SagaMouth::_update()
{
    const int64_t now   = esp_timer_get_time();
    const float seconds = std::clamp((now - _stepped_us) / 1e6f, 0.0f, 0.1f);
    _stepped_us         = now;

    Viseme viseme;
    if (!Visemes().At(now, viseme)) {
        viseme = getWeight() >= kOpenWeight ? Viseme::Schwa : Viseme::Rest;
    }

    MouthPose goal = MouthGoal(viseme, _mood);
    if (_mood == Mood::Sleepy) {
        const auto elapsed = static_cast<int32_t>(static_cast<uint32_t>(now / 1000) - _sleep_start_ms);
        goal.y -= eye::SleepLift(elapsed) / eye::kScale;
    }
    goal.tilt += _tilt;
    const float rate = viseme == Viseme::Rest ? MouthMotion::kRest : MouthMotion::kSpeech;
    const MouthPose& pose = _motion.step(goal, rate, viseme == Viseme::Closed, seconds);
    if (Moved(pose, _drawn)) {
        draw(pose);
    }
}

void SagaMouth::draw(const MouthPose& pose)
{
    const Box before = _box;
    _layer.clear(before);
    MouthOutline(pose, kMouthCentre, _outline, eye::kScale);
    _box   = Fill(_outline, kMouthPoints, _layer.pixels(), _layer.stride(), kMouthHeight);
    _drawn = pose;
    _layer.redraw(before);
    _layer.redraw(_box);
}
