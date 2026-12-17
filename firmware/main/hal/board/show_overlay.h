// SPDX-License-Identifier: MIT
#pragma once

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

    lv_obj_t* face_ = nullptr;
    lv_obj_t* panel_ = nullptr;
    lv_timer_t* timer_ = nullptr;
    Scene scene_;
    std::vector<RunningAnim> running_;
};

}  // namespace stackchan::show
