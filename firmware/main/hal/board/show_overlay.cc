// SPDX-License-Identifier: MIT
#include "show_overlay.h"
#include <algorithm>
#include <utility>

namespace stackchan::show {
namespace {

const lv_font_t* Font(int size)
{
    if (size == 16) return &lv_font_montserrat_16;
    if (size == 24) return &lv_font_montserrat_24;
    return &lv_font_montserrat_20;
}

void Draw(lv_layer_t* layer, const Command& cmd)
{
    const lv_color_t color = lv_color_hex(cmd.color);
    const int x = cmd.x, y = cmd.y;
    // StackChan flushes 20 rows at a time. Skip commands outside this strip
    // before LVGL allocates a draw task for them.
    const auto& strip = layer->buf_area;
    if (cmd.kind == Kind::Line) {
        if (std::max(y, cmd.y2) + cmd.stroke < strip.y1 || std::min(y, cmd.y2) - cmd.stroke > strip.y2) return;
        lv_draw_line_dsc_t line;
        lv_draw_line_dsc_init(&line);
        line.p1.x = x;
        line.p1.y = y;
        line.p2.x = cmd.x2;
        line.p2.y = cmd.y2;
        line.color = color;
        line.width = cmd.stroke;
        lv_draw_line(layer, &line);
        return;
    }

    if (cmd.kind == Kind::Label) {
        const auto* font = Font(cmd.font_size);
        const lv_area_t area{x, y, 319, y + font->line_height - 1};
        if (area.y2 < strip.y1 || area.y1 > strip.y2) return;
        lv_draw_label_dsc_t label;
        lv_draw_label_dsc_init(&label);
        label.text = cmd.text.c_str();
        label.color = color;
        label.font = font;
        label.flag = LV_TEXT_FLAG_EXPAND;
        lv_draw_label(layer, &label, &area);
        return;
    }

    lv_draw_rect_dsc_t rect;
    lv_draw_rect_dsc_init(&rect);
    rect.bg_color = color;
    rect.bg_opa = LV_OPA_COVER;
    lv_area_t area{x, y, x + cmd.width - 1, y + cmd.height - 1};
    if (cmd.kind != Kind::Rect) {
        const int r = cmd.radius;
        area = {x - r, y - r, x + r, y + r};
        rect.radius = LV_RADIUS_CIRCLE;
        if (cmd.kind == Kind::Ring) {
            rect.bg_opa = LV_OPA_TRANSP;
            rect.border_color = color;
            rect.border_width = cmd.stroke;
            rect.border_opa = LV_OPA_COVER;
        }
    }
    if (area.y2 >= strip.y1 && area.y1 <= strip.y2) lv_draw_rect(layer, &rect, &area);
}

}  // namespace

void Overlay::Setup(lv_obj_t* face)
{
    face_ = face;
    panel_ = lv_obj_create(lv_screen_active());
    lv_obj_remove_style_all(panel_);
    lv_obj_set_size(panel_, 320, 240);
    lv_obj_set_style_bg_color(panel_, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(panel_, LV_OPA_COVER, 0);
    lv_obj_remove_flag(panel_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(panel_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(panel_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(panel_, [](lv_event_t* event) {
        auto* self = static_cast<Overlay*>(lv_event_get_user_data(event));
        auto* layer = lv_event_get_layer(event);
        for (const auto& cmd : self->scene_) Draw(layer, cmd);
    }, LV_EVENT_DRAW_MAIN, this);
    lv_obj_add_event_cb(panel_, [](lv_event_t* event) {
        static_cast<Overlay*>(lv_event_get_user_data(event))->Dismiss();
    }, LV_EVENT_CLICKED, this);

    timer_ = lv_timer_create([](lv_timer_t* timer) {
        static_cast<Overlay*>(lv_timer_get_user_data(timer))->Dismiss();
    }, 1000, this);
    lv_timer_pause(timer_);
}

void Overlay::Show(Scene scene, int seconds)
{
    // Keep face animations from invalidating the static scene on every lip-sync tick.
    lv_obj_add_flag(face_, LV_OBJ_FLAG_HIDDEN);
    scene_ = std::move(scene);
    lv_obj_move_foreground(panel_);
    lv_obj_remove_flag(panel_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_invalidate(panel_);
    lv_timer_set_period(timer_, seconds * 1000);
    lv_timer_reset(timer_);
    lv_timer_resume(timer_);
}

void Overlay::Dismiss()
{
    if (scene_.empty()) return;
    lv_timer_pause(timer_);
    lv_obj_add_flag(panel_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(face_, LV_OBJ_FLAG_HIDDEN);
    scene_ = Scene{};
}

Overlay::~Overlay()
{
    if (timer_) lv_timer_delete(timer_);
    if (panel_) lv_obj_delete(panel_);
}

}  // namespace stackchan::show
