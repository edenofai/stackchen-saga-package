// SPDX-License-Identifier: MIT
#include "show_overlay.h"
#include <algorithm>
#include <cmath>
#include <utility>

namespace stackchan::show {
namespace {

constexpr float kDegToRad = 3.14159265f / 180.0f;

const lv_font_t* Font(int size)
{
    if (size == 16) return &lv_font_montserrat_16;
    if (size == 24) return &lv_font_montserrat_24;
    return &lv_font_montserrat_20;
}

lv_area_t Bounds(const Command& cmd)
{
    if (cmd.kind == Kind::Line) {
        const int pad = cmd.stroke + 1;
        return {std::min(cmd.x, cmd.x2) - pad, std::min(cmd.y, cmd.y2) - pad,
                std::max(cmd.x, cmd.x2) + pad, std::max(cmd.y, cmd.y2) + pad};
    }
    if (cmd.kind == Kind::Label) {
        return {cmd.x, cmd.y, kScreenWidth - 1, cmd.y + Font(cmd.font_size)->line_height - 1};
    }
    if (cmd.kind == Kind::Rect) {
        return {cmd.x, cmd.y, cmd.x + cmd.width - 1, cmd.y + cmd.height - 1};
    }
    const int r = cmd.radius + 1;
    return {cmd.x - r, cmd.y - r, cmd.x + r, cmd.y + r};
}

void Invalidate(lv_obj_t* panel, lv_area_t area)
{
    area.x1 = std::max<int32_t>(0, area.x1);
    area.y1 = std::max<int32_t>(0, area.y1);
    area.x2 = std::min<int32_t>(kScreenWidth - 1, area.x2);
    area.y2 = std::min<int32_t>(kScreenHeight - 1, area.y2);
    if (area.x1 <= area.x2 && area.y1 <= area.y2) lv_obj_invalidate_area(panel, &area);
}

lv_anim_path_cb_t PathCb(AnimEase ease)
{
    switch (ease) {
        case AnimEase::Linear:    return lv_anim_path_linear;
        case AnimEase::EaseIn:    return lv_anim_path_ease_in;
        case AnimEase::EaseOut:   return lv_anim_path_ease_out;
        case AnimEase::EaseInOut: return lv_anim_path_ease_in_out;
        case AnimEase::Overshoot: return lv_anim_path_overshoot;
        case AnimEase::Bounce:    return lv_anim_path_bounce;
    }
    return lv_anim_path_linear;
}

bool TouchesPosition(AnimProp prop)
{
    return prop == AnimProp::X || prop == AnimProp::Y || prop == AnimProp::X2 || prop == AnimProp::Y2 ||
           prop == AnimProp::Orbit;
}

bool SameChannel(const Animation& a, const Animation& b)
{
    if (a.target != b.target) return false;
    return a.prop == b.prop || ((a.prop == AnimProp::Orbit || b.prop == AnimProp::Orbit) &&
                                TouchesPosition(a.prop) && TouchesPosition(b.prop));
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
        if (x >= kScreenWidth) return;
        const auto* font = Font(cmd.font_size);
        const lv_area_t area{x, y, kScreenWidth - 1, y + font->line_height - 1};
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

Overlay::Overlay(lv_obj_t* face) : face_(face)
{
    panel_ = lv_obj_create(lv_screen_active());
    lv_obj_remove_style_all(panel_);
    lv_obj_set_size(panel_, kScreenWidth, kScreenHeight);
    lv_obj_set_style_bg_color(panel_, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(panel_, LV_OPA_COVER, 0);
    lv_obj_remove_flag(panel_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(panel_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(panel_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(panel_, [](lv_event_t* event) {
        auto* self = static_cast<Overlay*>(lv_event_get_user_data(event));
        auto* layer = lv_event_get_layer(event);
        for (const auto& cmd : self->scene_.commands) Draw(layer, cmd);
    }, LV_EVENT_DRAW_MAIN, this);
    lv_obj_add_event_cb(panel_, [](lv_event_t* event) {
        static_cast<Overlay*>(lv_event_get_user_data(event))->Dismiss();
    }, LV_EVENT_CLICKED, this);

    timer_ = lv_timer_create([](lv_timer_t* timer) {
        static_cast<Overlay*>(lv_timer_get_user_data(timer))->Dismiss();
    }, 1000, this);
    lv_timer_pause(timer_);
}

void Overlay::ApplyAnim(void* var, int32_t value)
{
    const auto* run = static_cast<RunningAnim*>(var);
    auto* self = run->overlay;
    const auto& anim = self->scene_.animations[run->index];
    auto& cmd = self->scene_.commands[anim.target];
    const lv_area_t before = Bounds(cmd);

    bool changed = false;
    auto assign = [&](int& field, int next) {
        if (field == next) return;
        field = next;
        changed = true;
    };

    switch (anim.prop) {
        case AnimProp::X:      assign(cmd.x, std::clamp<int>(value, -kScreenWidth, 2 * kScreenWidth - 1)); break;
        case AnimProp::Y:      assign(cmd.y, std::clamp<int>(value, -kScreenHeight, 2 * kScreenHeight - 1)); break;
        case AnimProp::W:      assign(cmd.width, std::clamp<int>(value, 1, kScreenWidth)); break;
        case AnimProp::H:      assign(cmd.height, std::clamp<int>(value, 1, kScreenHeight)); break;
        case AnimProp::Radius: assign(cmd.radius, std::clamp<int>(value, 1, kMaxRadius)); break;
        case AnimProp::Stroke: assign(cmd.stroke, std::clamp<int>(value, 1, kMaxStroke)); break;
        case AnimProp::X2:     assign(cmd.x2, std::clamp<int>(value, -kScreenWidth, 2 * kScreenWidth - 1)); break;
        case AnimProp::Y2:     assign(cmd.y2, std::clamp<int>(value, -kScreenHeight, 2 * kScreenHeight - 1)); break;
        case AnimProp::Orbit: {
            const float rad = static_cast<float>(value) * kDegToRad;
            const int nx = anim.cx + static_cast<int>(std::lround(std::cos(rad) * anim.orbit_r));
            const int ny = anim.cy + static_cast<int>(std::lround(std::sin(rad) * anim.orbit_r));
            assign(cmd.kind == Kind::Line ? cmd.x2 : cmd.x, nx);
            assign(cmd.kind == Kind::Line ? cmd.y2 : cmd.y, ny);
            break;
        }
    }
    if (!changed) return;
    Invalidate(self->panel_, before);
    Invalidate(self->panel_, Bounds(cmd));
}

void Overlay::StartAnimations()
{
    if (scene_.animations.empty()) return;
    // Fixed storage gives each lv_anim a distinct, stable var pointer until StopAnimations().
    running_.resize(scene_.animations.size());
    for (size_t i = 0; i < scene_.animations.size(); ++i) {
        const auto& anim = scene_.animations[i];
        running_[i] = {this, i};

        bool early = true;
        for (size_t j = 0; j < scene_.animations.size(); ++j) {
            if (j == i) continue;
            const auto& other = scene_.animations[j];
            if (SameChannel(anim, other) &&
                (other.delay_ms < anim.delay_ms || (other.delay_ms == anim.delay_ms && j < i))) {
                early = false;
                break;
            }
        }

        lv_anim_t a;
        lv_anim_init(&a);
        lv_anim_set_var(&a, &running_[i]);
        lv_anim_set_exec_cb(&a, ApplyAnim);
        lv_anim_set_values(&a, anim.from, anim.to);
        lv_anim_set_duration(&a, anim.duration_ms);
        if (anim.delay_ms > 0) lv_anim_set_delay(&a, anim.delay_ms);
        lv_anim_set_path_cb(&a, PathCb(anim.ease));
        if (anim.mode == AnimMode::Loop) {
            lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
        } else if (anim.mode == AnimMode::PingPong) {
            lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
            lv_anim_set_reverse_duration(&a, anim.duration_ms);
        }
        lv_anim_set_early_apply(&a, early);
        lv_anim_start(&a);
    }
}

void Overlay::StopAnimations()
{
    for (auto& run : running_) lv_anim_delete(&run, nullptr);
    running_.clear();
}

void Overlay::Show(Scene scene, int seconds)
{
    StopAnimations();
    // Keep face animations from invalidating the scene on every lip-sync tick.
    lv_obj_add_flag(face_, LV_OBJ_FLAG_HIDDEN);
    scene_ = std::move(scene);
    lv_obj_move_foreground(panel_);
    lv_obj_remove_flag(panel_, LV_OBJ_FLAG_HIDDEN);
    StartAnimations();
    lv_obj_invalidate(panel_);
    lv_timer_set_period(timer_, seconds * 1000);
    lv_timer_reset(timer_);
    lv_timer_resume(timer_);
}

void Overlay::Dismiss()
{
    if (scene_.commands.empty()) return;
    StopAnimations();
    lv_timer_pause(timer_);
    lv_obj_add_flag(panel_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(face_, LV_OBJ_FLAG_HIDDEN);
    scene_ = Scene{};
}

Overlay::~Overlay()
{
    Dismiss();
    lv_timer_delete(timer_);
    lv_obj_delete(panel_);
}

}  // namespace stackchan::show
