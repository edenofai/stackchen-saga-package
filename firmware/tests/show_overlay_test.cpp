// SPDX-License-Identifier: MIT
#include <hal/board/show_overlay.h>
#include <algorithm>
#include <cassert>
#include <cstring>

using namespace stackchan::show;

int main()
{
    lv_init();
    auto* display = lv_display_create(320, 240);
    static uint16_t pixels[240][320];
    static uint16_t buffer[20][320];
    static size_t transferred = 0;
    lv_display_set_buffers(display, buffer, nullptr, sizeof(buffer), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, [](lv_display_t* d, const lv_area_t* area, uint8_t* data) {
        transferred += lv_area_get_size(area);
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

        auto advance = [&](uint32_t ms) {
            for (uint32_t elapsed = 0; elapsed < ms; elapsed += 25) {
                lv_tick_inc(std::min<uint32_t>(25, ms - elapsed));
                lv_timer_handler();
            }
            lv_refr_now(display);
        };

        // Native linear animation moves the circle and clears its old dirty area.
        overlay.Show(*Parse("circle 00FF00 100 120 8\nanim 0 x 20 200 400 linear once 0"), 5);
        lv_refr_now(display);
        assert(pixels[120][20] == 0x07e0 && pixels[120][200] == 0);
        advance(200);
        assert(pixels[120][20] == 0 && pixels[120][110] == 0x07e0);
        advance(250);
        assert(pixels[120][110] == 0 && pixels[120][200] == 0x07e0);

        // Speech limits redraws, while the animation clock keeps running.
        overlay.SetSpeaking(true);
        overlay.Show(*Parse("circle 00FF00 20 120 5\nanim 0 x 20 120 100 linear once 0"), 5);
        lv_refr_now(display);
        transferred = 0;
        advance(66);
        assert(transferred == 0 && pixels[120][20] == 0x07e0);
        advance(1);
        assert(transferred > 0 && pixels[120][20] == 0);
        transferred = 0;
        advance(50);
        assert(transferred == 0 && lv_anim_count_running() == 0);
        lv_tick_inc(40);
        lv_timer_handler();  // The last frame must arrive without a forced refresh.
        assert(pixels[120][120] == 0x07e0 && pixels[120][70] == 0);

        // Returning to listening restores normal cadence on the same drawing.
        overlay.Show(*Parse("circle 00FF00 20 120 5\nanim 0 x 20 120 100 linear once 0"), 5);
        lv_refr_now(display);
        transferred = 0;
        advance(40);
        assert(transferred == 0);
        overlay.SetSpeaking(false);
        lv_refr_now(display);
        assert(transferred > 0 && pixels[120][20] == 0);

        // A moving label must erase overhanging glyphs and redraw only its own span.
        overlay.Show(*Parse("label FFFFFF 10 40 24 j°f\nanim 0 x 10 90 100 linear once 0"), 5);
        lv_refr_now(display);
        uint16_t original[32][64];
        for (int row = 0; row < 32; ++row) {
            std::memcpy(original[row], pixels[40 + row], sizeof(original[row]));
        }
        transferred = 0;
        lv_tick_inc(100);
        lv_timer_handler();
        lv_refr_now(display);
        assert(transferred > 0 && transferred < 320 * 20);
        for (int row = 0; row < 32; ++row) {
            assert(std::memcmp(original[row], &pixels[40 + row][80], sizeof(original[row])) == 0);
            for (int x = 0; x < 64; ++x) assert(pixels[40 + row][x] == 0);
        }

        // Exercise more independent moves than the region buffer can hold.
        std::string dots;
        const auto dotY = [](int i) { return 10 + i / 8 * 55 + i % 2 * 25; };
        for (int i = 0; i < 32; ++i) {
            const int x = 10 + i % 8 * 38;
            dots += "circle 00FF00 " + std::to_string(x) + " " + std::to_string(dotY(i)) + " 6\n";
            dots += "anim " + std::to_string(i) + " x " + std::to_string(x) + " " +
                    std::to_string(x + 16) + " 100 linear once 0\n";
        }
        overlay.Show(*Parse(dots), 5);
        lv_refr_now(display);
        transferred = 0;
        lv_tick_inc(100);
        lv_timer_handler();
        lv_tick_inc(40);
        lv_timer_handler();  // Allow the display timer to refresh without forcing it.
        assert(transferred > 0 && transferred < 320 * 240);
        for (int i = 0; i < 32; ++i) {
            const int x = 10 + i % 8 * 38;
            const int y = dotY(i);
            assert(pixels[y][x] == 0 && pixels[y][x + 16] == 0x07e0);
        }

        // Chained animations on the same channel wait for their delay without clobbering the first.
        overlay.Show(*Parse("circle 00FF00 100 120 6\n"
                            "anim 0 x 20 100 200 linear once 0\n"
                            "anim 0 x 100 200 200 linear once 200"), 5);
        lv_refr_now(display);
        assert(pixels[120][20] == 0x07e0 && pixels[120][100] == 0);
        advance(200);
        assert(pixels[120][100] == 0x07e0);
        advance(250);
        assert(pixels[120][200] == 0x07e0);

        // A delayed animation replaces a running loop even when declared first.
        overlay.Show(*Parse("circle 00FF00 100 120 6\n"
                            "anim 0 x 200 200 100 linear once 100\n"
                            "anim 0 x 20 120 400 linear loop 0"), 5);
        lv_refr_now(display);
        assert(pixels[120][20] == 0x07e0 && pixels[120][200] == 0);
        advance(300);
        assert(pixels[120][200] == 0x07e0);
        assert(lv_anim_count_running() == 0);

        // The line's anchor can animate independently of its orbiting endpoint.
        overlay.Show(*Parse("line FFFFFF 20 120 100 120 2\n"
                            "orbit 0 160 120 40 0 180 400 linear once 0\n"
                            "anim 0 x 80 120 100 linear once 100"), 5);
        lv_refr_now(display);
        assert(pixels[120][35] == 0 && pixels[120][90] == 0xffff);
        advance(200);
        assert(pixels[143][143] == 0xffff);

        // Orbit moves a circle's center and a line's endpoint, and overshoot clamps safely.
        overlay.Show(*Parse("circle 00FF00 160 120 6\nline FFFFFF 160 120 220 120 2\n"
                            "orbit 0 160 120 60 0 180 400 linear loop 0\n"
                            "orbit 1 160 120 40 0 90 200 linear once 0\n"
                            "anim 0 radius 10 1 200 overshoot once 0"), 5);
        lv_refr_now(display);
        assert(pixels[120][220] == 0x07e0);
        advance(200);
        assert(pixels[180][160] == 0x07e0 && pixels[120][220] == 0);
        assert(pixels[155][160] == 0xffff);

        // Ping-pong loops back and teardown stops active infinite animations cleanly.
        overlay.Show(*Parse("circle 00FF00 20 120 6\nanim 0 x 20 200 200 linear pingpong 0"), 5);
        lv_refr_now(display);
        advance(200);
        assert(pixels[120][200] == 0x07e0);
        advance(200);
        assert(pixels[120][20] == 0x07e0);
    }
    assert(!lv_obj_has_flag(face, LV_OBJ_FLAG_HIDDEN));
    assert(lv_obj_get_child_count(lv_screen_active()) == 1);
    lv_tick_inc(1100);
    lv_timer_handler();  // teardown must also remove pending expiry and animation callbacks
    lv_display_delete(display);
    lv_deinit();
}
