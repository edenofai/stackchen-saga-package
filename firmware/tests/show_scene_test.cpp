// SPDX-License-Identifier: MIT
#include <stackchan/show/scene.h>
#include <cassert>

using namespace stackchan::show;

int main()
{
    auto scene = Parse("rect 111122 0 0 320 240\ncircle FFC24A -1 10 4\nring 99bbff 160 120 90 3\n"
                       "line FFC24A -320 -240 639 479 2\nlabel FFC24A 5 30 20 Hello world");
    assert(scene && scene->size() == 5);
    assert(scene->front().width == 320 && scene->front().height == 240);
    assert((*scene)[1].kind == Kind::Circle && (*scene)[1].x == -1 && (*scene)[1].radius == 4);
    assert((*scene)[2].color == 0x99bbff && (*scene)[2].stroke == 3);
    assert((*scene)[3].x == -320 && (*scene)[3].y == -240 && (*scene)[3].x2 == 639 && (*scene)[3].y2 == 479);
    assert(scene->back().text == "Hello world" && scene->back().font_size == 20);

    const auto symbols = Parse("label FFC24A 0 0 24 20° • OK");
    assert(symbols && symbols->front().text == "20° • OK");

    for (auto bad : {"", "unknown FFC24A 0 0", "circle 123 0 0 1", "circle FFC24A -321 3 4",
                     "circle 00GG00 0 0 1", "rect FFC24A 0 0 0 1", "line FFC24A 0 0 320 480 2",
                     "label FFC24A 0 0 18 Hello", "label FFC24A 0 0 16", "label FFC24A 0 0 16 Hi\r",
                     "label FFC24A 0 0 20 你好", "label FFC24A 0 0 20 \xE2\x80",
                     "circle FFC24A 1 2 3\ninvalid", "ring FFC24A 1 2 3 17", "rect FFC24A 1 2 3 4 extra"}) {
        assert(!Parse(bad));
    }
    assert(!Parse("label FFC24A 0 0 24 " + std::string(97, 'x')));
    assert(!Parse(std::string(kMaxBytes + 1, 'x')));
    std::string many;
    for (size_t i = 0; i < kMaxCommands; ++i) many += "circle 123456 1 2 3\n";
    assert(Parse(many));
    assert(!Parse(many + "circle 123456 1 2 3\n"));
    assert(!Parse(many + "circle 123456 1 2 3"));
}
