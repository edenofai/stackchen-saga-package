// SPDX-License-Identifier: MIT
#pragma once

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
    lv_obj_t* face_ = nullptr;
    lv_obj_t* panel_ = nullptr;
    lv_timer_t* timer_ = nullptr;
    Scene scene_;
};

}  // namespace stackchan::show
