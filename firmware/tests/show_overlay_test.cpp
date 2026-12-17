// SPDX-License-Identifier: MIT
#include <hal/board/show_overlay.h>
#include <cassert>
#include <cstring>

using namespace stackchan::show;

int main()
{
    lv_init();
    auto* display = lv_display_create(320, 240);
    static uint16_t pixels[240][320];
    static uint16_t buffer[20][320];
    lv_display_set_buffers(display, buffer, nullptr, sizeof(buffer), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, [](lv_display_t* d, const lv_area_t* area, uint8_t* data) {
        const size_t bytes = lv_area_get_width(area) * sizeof(uint16_t);
        for (int y = area->y1; y <= area->y2; ++y) {
            std::memcpy(&pixels[y][area->x1], data, bytes);
            data += bytes;
        }
        lv_display_flush_ready(d);
    });
    auto* face = lv_obj_create(lv_screen_active());
    {
        Overlay overlay(face);
        auto* panel = lv_obj_get_child(lv_screen_active(), -1);
        overlay.Show(*Parse("rect FF0000 0 0 320 240\ncircle 00FF00 160 120 20\nring 0000FF 160 120 50 4\n"
                            "line FFFFFF 0 20 319 20 2\nlabel FFFFFF 5 30 20 Hello"), 1);
        lv_refr_now(display);
        assert(lv_obj_has_flag(face, LV_OBJ_FLAG_HIDDEN));
        assert(pixels[0][0] == 0xf800 && pixels[120][160] == 0x07e0);
        assert(pixels[120][208] == 0x001f && pixels[20][25] == 0xffff);

        bool text_visible = false;
        for (int y = 30; y < 54; ++y) {
            for (int x = 5; x < 60; ++x) text_visible |= pixels[y][x] != 0xf800;
        }
        assert(text_visible);

        overlay.Show(*Parse("rect FF0000 -20 -10 40 30\ncircle 00FF00 -10 70 20\nring 0000FF 330 70 25 4\n"
                            "line FFFFFF -20 120 340 120 2\nline FFFFFF 160 -20 160 260 2\n"
                            "rect FFFF00 300 220 40 40\nlabel FFFFFF -10 160 20 Hello\n"
                            "label FFFFFF 320 160 20 Hidden"), 1);
        lv_refr_now(display);
        assert(pixels[0][0] == 0xf800 && pixels[19][19] == 0xf800);
        assert(pixels[19][20] == 0 && pixels[20][19] == 0 && pixels[239][319] == 0xffe0);
        assert(pixels[70][0] == 0x07e0 && pixels[70][307] == 0x001f);
        assert(pixels[120][0] == 0xffff && pixels[120][319] == 0xffff);
        assert(pixels[0][160] == 0xffff && pixels[239][160] == 0xffff);

        text_visible = false;
        for (int y = 160; y < 184; ++y) {
            for (int x = 0; x < 40; ++x) text_visible |= pixels[y][x] != 0;
            assert(pixels[y][319] == 0);
        }
        assert(text_visible);

        lv_tick_inc(800);
        overlay.Show(*Parse("rect 0000FF 0 0 320 240"), 2);
        lv_tick_inc(300);
        lv_timer_handler();
        assert(lv_obj_has_flag(face, LV_OBJ_FLAG_HIDDEN) && pixels[120][160] == 0x001f);
        lv_tick_inc(1700);
        lv_timer_handler();
        assert(!lv_obj_has_flag(face, LV_OBJ_FLAG_HIDDEN));

        overlay.Show(*Parse("circle FFC24A 160 120 5"), 10);
        lv_obj_send_event(panel, LV_EVENT_CLICKED, nullptr);
        assert(lv_obj_has_flag(panel, LV_OBJ_FLAG_HIDDEN));
        assert(!lv_obj_has_flag(face, LV_OBJ_FLAG_HIDDEN));

        overlay.Show(*Parse("circle FFC24A 160 120 5"), 1);
    }
    assert(!lv_obj_has_flag(face, LV_OBJ_FLAG_HIDDEN));
    assert(lv_obj_get_child_count(lv_screen_active()) == 1);
    lv_tick_inc(1100);
    lv_timer_handler();  // teardown must also remove the pending expiry callback
    lv_display_delete(display);
    lv_deinit();
}
