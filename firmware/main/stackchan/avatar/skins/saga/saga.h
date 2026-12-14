/*
 * Saga's honey-amber face for AI.AGENT.
 *
 * SPDX-License-Identifier: MIT
 */
#pragma once
#include "../default/default.h"
#include "eye_art.h"

namespace stackchan::avatar {

class SagaAvatar : public Avatar {
public:
    void init(lv_obj_t* parent, const lv_font_t* font = &lv_font_montserrat_16);
    void setEmotion(const Emotion& emotion) override;
    uitk::lvgl_cpp::Container* getPanel() const;

private:
    void dress(Decorator& decorator) override;

    std::unique_ptr<uitk::lvgl_cpp::Container> _pannel;
};

/**
 * @brief An amber shape on the face, drawn from 8-bit coverage
 *
 */
class SagaLayer {
public:
    // The pixels from (left, top) on the 320 x 240 face.
    SagaLayer(lv_obj_t* parent, int left, int top, int width, int height);
    ~SagaLayer();

    uint8_t* pixels() const;
    int stride() const;
    void clear(const lipsync::Box& box);
    void redraw(const lipsync::Box& box);  // the pixels in box changed
    void move(int x, int y);               // from where it was made
    void setHidden(bool hidden);
    void setTransform(int scale, int rotation);

private:
    lv_obj_t* _canvas;
    lv_draw_buf_t* _buffer;
    int _x, _y;
};

class SagaEye : public Feature {
public:
    SagaEye(lv_obj_t* parent, bool left, uint32_t now);
    void setEmotion(const Emotion& emotion) override;
    Emotion getEmotion() const override { return _line.to; }
    void setVisible(bool visible) override;
    void _update() override;

private:
    SagaLayer _layer;
    bool _left;
    eye::Timeline _line;
    eye::Frame _drawn{};
    bool _dirty = true;
    lipsync::Box _box{};
    int _x = 0, _y = 0, _scale = 256, _turn = 0;
};

/**
 * @brief The mouth. It follows the poses that arrive with speech; without them it is closed or, at weight 30
 * and above, open
 *
 */
class SagaMouth : public Feature {
public:
    explicit SagaMouth(lv_obj_t* parent);

    void setPosition(const uitk::Vector2i& position) override;
    void setRotation(int rotation) override;
    void setEmotion(const Emotion& emotion) override;
    void setVisible(bool visible) override;
    void _update() override;

private:
    void draw(const lipsync::MouthPose& pose);

    SagaLayer _layer;
    lipsync::Mood _mood     = lipsync::Mood::Neutral;
    lipsync::MouthMotion _motion;
    lipsync::MouthPose _drawn{};
    lipsync::Box _box{};
    float _tilt         = 0;  // degrees clockwise, from setRotation
    int64_t _stepped_us = 0;
    uint32_t _sleep_start_ms = 0;
    lipsync::Point _outline[lipsync::kMouthPoints];
};

}  // namespace stackchan::avatar
