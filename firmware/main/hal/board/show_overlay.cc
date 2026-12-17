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

lv_area_t Bounds(const Command& cmd)
{
    if (cmd.kind == Kind::Line) {
        const int pad = cmd.stroke;
        return {std::min(cmd.x, cmd.x2) - pad, std::min(cmd.y, cmd.y2) - pad,
                std::max(cmd.x, cmd.x2) + pad, std::max(cmd.y, cmd.y2) + pad};
    }
    if (cmd.kind == Kind::Label) {
        return {cmd.x, cmd.y, kScreenWidth - 1, cmd.y + Font(cmd.font_size)->line_height - 1};
    }
    if (cmd.kind == Kind::Rect) {
        return {cmd.x, cmd.y, cmd.x + cmd.width - 1, cmd.y + cmd.height - 1};
    }
    const int r = cmd.radius;
    return {cmd.x - r, cmd.y - r, cmd.x + r, cmd.y + r};
}

int OrbitOffset(int angle, int radius)
{
    const int offset = lv_trigo_sin(angle) * radius;
    constexpr int half = LV_TRIGO_SIN_MAX / 2;
    return (offset + (offset < 0 ? -half : half)) / LV_TRIGO_SIN_MAX;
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

bool Overlaps(const Animation& a, const Animation& b, Kind kind)
{
    if (a.target != b.target) return false;
    if (a.prop == b.prop) return true;
    if (a.prop != AnimProp::Orbit && b.prop != AnimProp::Orbit) return false;
    const auto prop = a.prop == AnimProp::Orbit ? b.prop : a.prop;
    return kind == Kind::Line ? (prop == AnimProp::X2 || prop == AnimProp::Y2)
                              : (prop == AnimProp::X || prop == AnimProp::Y);
}

void Draw(lv_layer_t* layer, const Command& cmd)
{
    const lv_area_t area = Bounds(cmd);
    // Skip commands outside the current display buffer before allocating draw tasks.
    const auto& buffer = layer->buf_area;
    if (area.x1 > area.x2 || area.x2 < buffer.x1 || area.x1 > buffer.x2 ||
        area.y2 < buffer.y1 || area.y1 > buffer.y2) return;
    const lv_color_t color = lv_color_hex(cmd.color);
    if (cmd.kind == Kind::Line) {
        lv_draw_line_dsc_t line;
        lv_draw_line_dsc_init(&line);
        line.p1.x = cmd.x;
        line.p1.y = cmd.y;
        line.p2.x = cmd.x2;
        line.p2.y = cmd.y2;
        line.color = color;
        line.width = cmd.stroke;
        lv_draw_line(layer, &line);
        return;
    }

    if (cmd.kind == Kind::Label) {
        lv_draw_label_dsc_t label;
        lv_draw_label_dsc_init(&label);
        label.text = cmd.text.c_str();
        label.color = color;
        label.font = Font(cmd.font_size);
        label.flag = LV_TEXT_FLAG_EXPAND;
        lv_draw_label(layer, &label, &area);
        return;
    }

    lv_draw_rect_dsc_t rect;
    lv_draw_rect_dsc_init(&rect);
    rect.bg_color = color;
    rect.bg_opa = LV_OPA_COVER;
    if (cmd.kind != Kind::Rect) {
        rect.radius = LV_RADIUS_CIRCLE;
        if (cmd.kind == Kind::Ring) {
            rect.bg_opa = LV_OPA_TRANSP;
            rect.border_color = color;
            rect.border_width = cmd.stroke;
            rect.border_opa = LV_OPA_COVER;
        }
    }
    lv_draw_rect(layer, &rect, &area);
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
            const int nx = anim.cx + OrbitOffset(value + 90, anim.orbit_r);
            const int ny = anim.cy + OrbitOffset(value, anim.orbit_r);
            assign(cmd.kind == Kind::Line ? cmd.x2 : cmd.x, nx);
            assign(cmd.kind == Kind::Line ? cmd.y2 : cmd.y, ny);
            break;
        }
    }
    if (!changed) return;
    if (before.x1 <= before.x2) lv_obj_invalidate_area(self->panel_, &before);
    const auto after = Bounds(cmd);
    if (after.x1 <= after.x2) lv_obj_invalidate_area(self->panel_, &after);
}

void Overlay::OnAnimStart(lv_anim_t* a)
{
    const auto& run = *static_cast<RunningAnim*>(a->var);
    auto& self = *run.overlay;
    const auto& anim = self.scene_.animations[run.index];
    const auto kind = self.scene_.commands[anim.target].kind;

    // A later start takes over the affected properties for the rest of the scene.
    for (size_t i = 0; i < run.index; ++i) {
        if (Overlaps(self.scene_.animations[i], anim, kind)) lv_anim_delete(&self.running_[i], ApplyAnim);
    }
    // LVGL calls the start callback again on repeats and reversals.
    lv_anim_set_start_cb(a, nullptr);
}

void Overlay::StartAnimations()
{
    auto& animations = scene_.animations;
    std::stable_sort(animations.begin(), animations.end(), [](const Animation& a, const Animation& b) {
        return a.delay_ms < b.delay_ms;
    });
    // LVGL retains each entry's address until its animation is deleted.
    running_.resize(animations.size());
    for (size_t i = 0; i < animations.size(); ++i) {
        running_[i] = {this, i};
        const auto& anim = animations[i];
        const auto kind = scene_.commands[anim.target].kind;
        // Show the first animation's starting value during its delay.
        if (anim.delay_ms == 0 || std::none_of(animations.begin(), animations.begin() + i, [&](const Animation& other) {
                return Overlaps(other, anim, kind);
            })) {
            ApplyAnim(&running_[i], anim.from);
        }
    }

    // LVGL inserts at the head. Register in reverse so a single tick processes starts in order.
    for (auto it = running_.rbegin(); it != running_.rend(); ++it) {
        const auto& anim = animations[it->index];
        lv_anim_t a;
        lv_anim_init(&a);
        lv_anim_set_var(&a, &*it);
        lv_anim_set_exec_cb(&a, ApplyAnim);
        lv_anim_set_start_cb(&a, OnAnimStart);
        lv_anim_set_values(&a, anim.from, anim.to);
        lv_anim_set_duration(&a, anim.duration_ms);
        lv_anim_set_delay(&a, anim.delay_ms);
        lv_anim_set_path_cb(&a, PathCb(anim.ease));
        if (anim.mode != AnimMode::Once) {
            lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
        }
        if (anim.mode == AnimMode::PingPong) {
            lv_anim_set_reverse_duration(&a, anim.duration_ms);
        }
        lv_anim_set_early_apply(&a, false);
        lv_anim_start(&a);
    }
}

void Overlay::StopAnimations()
{
    for (auto& run : running_) lv_anim_delete(&run, ApplyAnim);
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
