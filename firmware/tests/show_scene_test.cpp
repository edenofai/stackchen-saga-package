// SPDX-License-Identifier: MIT
#include <stackchan/show/scene.h>
#include <cassert>

using namespace stackchan::show;

int main()
{
    auto scene = Parse("rect 111122 0 0 320 240\ncircle FFC24A -1 10 4\nring 99bbff 160 120 90 3\n"
                       "line FFC24A -320 -240 639 479 2\nlabel FFC24A 5 30 20 Hello world");
    assert(scene && scene->commands.size() == 5 && scene->animations.empty());
    assert(scene->commands.front().width == 320 && scene->commands.front().height == 240);
    assert(scene->commands[1].kind == Kind::Circle && scene->commands[1].x == -1 && scene->commands[1].radius == 4);
    assert(scene->commands[2].color == 0x99bbff && scene->commands[2].stroke == 3);
    assert(scene->commands[3].x == -320 && scene->commands[3].y == -240 &&
           scene->commands[3].x2 == 639 && scene->commands[3].y2 == 479);
    assert(scene->commands.back().text == "Hello world" && scene->commands.back().font_size == 20);

    const auto symbols = Parse("label FFC24A 0 0 24 20° • OK");
    assert(symbols && symbols->commands.front().text == "20° • OK");

    const auto animated = Parse(
        "rect 111122 10 100 30 20\ncircle FFC24A 160 120 8\nring 99bbff 160 120 40 2\nline FFFFFF 160 120 160 60 2\n"
        "anim 0 h 1 120 800 ease_out once 100\n"
        "anim 1 radius 4 20 600 overshoot pingpong 0\n"
        "anim 2 width 1 16 500 bounce loop 50\n"
        "anim 3 x2 -320 639 1000 ease_in once 0\n"
        "orbit 1 160 120 60 -90 270 2000 linear loop 0");
    assert(animated && animated->commands.size() == 4 && animated->animations.size() == 5);
    assert(animated->animations[0].target == 0 && animated->animations[0].prop == AnimProp::H &&
           animated->animations[0].from == 1 && animated->animations[0].to == 120 &&
           animated->animations[0].duration_ms == 800 && animated->animations[0].delay_ms == 100 &&
           animated->animations[0].ease == AnimEase::EaseOut && animated->animations[0].mode == AnimMode::Once);
    assert(animated->animations[1].prop == AnimProp::Radius && animated->animations[1].ease == AnimEase::Overshoot &&
           animated->animations[1].mode == AnimMode::PingPong);
    assert(animated->animations[2].prop == AnimProp::Stroke && animated->animations[2].ease == AnimEase::Bounce &&
           animated->animations[2].mode == AnimMode::Loop);
    assert(animated->animations[4].prop == AnimProp::Orbit && animated->animations[4].cx == 160 &&
           animated->animations[4].cy == 120 && animated->animations[4].orbit_r == 60 &&
           animated->animations[4].from == -90 && animated->animations[4].to == 270);

    for (auto bad : {"", "unknown FFC24A 0 0", "circle 123 0 0 1", "circle FFC24A -321 3 4",
                     "circle 00GG00 0 0 1", "rect FFC24A 0 0 0 1", "line FFC24A 0 0 320 480 2",
                     "label FFC24A 0 0 18 Hello", "label FFC24A 0 0 16", "label FFC24A 0 0 16 Hi\r",
                     "circle FFC24A 1x 2 3", "circle FFC24A 1 2 3x", "circle FFC24A 1  2 3",
                     "circle FFC24A 1 2 3\n\n", "label FFC24A 0 0 20hello",
                     "label FFC24A 0 0 20 你好", "label FFC24A 0 0 20 \xE2\x80",
                     "circle FFC24A 1 2 3\ninvalid", "ring FFC24A 1 2 3 17", "rect FFC24A 1 2 3 4 extra",
                     "anim 0 x 0 10 500 linear once 0",
                     "circle FFC24A 1 2 3\nanim 1 x 0 10 500 linear once 0",
                     "circle FFC24A 1 2 3\nanim 0 w 1 10 500 linear once 0",
                     "rect FFC24A 1 2 3 4\nanim 0 radius 1 10 500 linear once 0",
                     "circle FFC24A 1 2 3\nanim 0 width 1 4 500 linear once 0",
                     "circle FFC24A 1 2 3\nanim 0 x2 0 10 500 linear once 0",
                     "circle FFC24A 1 2 3\nanim 0 radius 0 10 500 linear once 0",
                     "circle FFC24A 1 2 3\nanim 0 x 0 10 49 linear once 0",
                     "circle FFC24A 1 2 3\nanim 0 x 0 10 30001 linear once 0",
                     "circle FFC24A 1 2 3\nanim 0 x 0 10 500 cubic once 0",
                     "circle FFC24A 1 2 3\nanim 0 x 0 10 500 linear repeat 0",
                     "circle FFC24A 1 2 3\nanim 0 x 0 10 500 linear once -1",
                     "circle FFC24A 1 2 3\nanim 0 x 0 10 500 linear once 0 extra",
                     "circle FFC24A 1 2 3\norbit 0 160 120 0 0 360 1000 linear loop 0",
                     "circle FFC24A 1 2 3\norbit 0 160 120 321 0 360 1000 linear loop 0",
                     "circle FFC24A 1 2 3\norbit 0 160 120 50 -3601 360 1000 linear loop 0"}) {
        assert(!Parse(bad));
    }
    assert(!Parse("label FFC24A 0 0 24 " + std::string(97, 'x')));
    assert(!Parse(std::string(kMaxBytes + 1, 'x')));
    std::string many;
    for (size_t i = 0; i < kMaxCommands; ++i) many += "circle 123456 1 2 3\n";
    assert(Parse(many));
    assert(!Parse(many + "circle 123456 1 2 3\n"));
    assert(!Parse(many + "circle 123456 1 2 3"));

    std::string many_anims = "circle 123456 1 2 3\n";
    for (size_t i = 0; i < kMaxAnimations; ++i) many_anims += "anim 0 x 0 10 500 linear once 0\n";
    assert(Parse(many_anims));
    assert(!Parse(many_anims + "anim 0 x 0 10 500 linear once 0\n"));
}
