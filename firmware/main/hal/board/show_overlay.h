// SPDX-License-Identifier: MIT
#pragma once

#include <array>
#include <cstddef>
#include <vector>
#include <lvgl.h>
#include <stackchan/show/scene.h>

namespace stackchan::show {

// All operations run under the LVGL lock, including the tap and timer callbacks.
class Overlay {
public:
    explicit Overlay(lv_obj_t* face);
    Overlay(const Overlay&) = delete;
    Overlay& operator=(const Overlay&) = delete;
    void Show(Scene scene, int seconds);
    void SetSpeaking(bool speaking) { speaking_ = speaking; }
    void Dismiss();
    ~Overlay();

private:
    struct RunningAnim {
        Overlay* overlay;
        size_t index;
    };

    void StartAnimations();
    void StopAnimations();
    static void ApplyAnim(void* var, int32_t value);
    static void OnAnimStart(lv_anim_t* a);
    void Invalidate(lv_area_t area);
    static void OnRefresh(lv_event_t* event);

    lv_obj_t* face_ = nullptr;
    lv_obj_t* panel_ = nullptr;
    lv_timer_t* timer_ = nullptr;
    Scene scene_;
    std::vector<RunningAnim> running_;
    // Cap pending regions at the number of 20-row transfers in a full frame.
    // Exceeding LVGL's own 32-area queue forces a full refresh.
    std::array<lv_area_t, kScreenHeight / 20> dirty_;
    size_t dirty_count_ = 0;
    bool speaking_ = false;
    uint32_t last_frame_ms_ = 0;
};

}  // namespace stackchan::show
