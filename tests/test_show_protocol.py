import asyncio
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from stackchan.tools.show import compile_scene


@unittest.skipUnless(shutil.which("c++"), "needs a C++ compiler")
class ShowProtocolTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        firmware = Path(__file__).resolve().parents[1] / "firmware" / "main"
        folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.parser = folder / "parse_scene"
        subprocess.run([
            "c++", "-std=c++17", "-I", str(firmware), str(firmware / "stackchan/show/scene.cpp"),
            "-x", "c++", "-", "-o", str(cls.parser),
        ], input=b"""
            #include <stackchan/show/scene.h>
            #include <iostream>
            #include <iterator>
            #include <string>

            int main() {
                const std::string scene{std::istreambuf_iterator<char>{std::cin}, {}};
                return stackchan::show::Parse(scene) ? 0 : 1;
            }
        """, check=True, timeout=30)

    async def check_scene(self, code: str, scene: str, *, accepted: bool) -> None:
        with self.subTest(code=code):
            if accepted:
                scene_to_parse = await compile_scene(code)
                self.assertEqual(scene_to_parse, scene)
            else:
                with self.assertRaises(ValueError):
                    await compile_scene(code)
                scene_to_parse = scene
            parsed = await asyncio.to_thread(subprocess.run, [self.parser], input=scene_to_parse.encode(), timeout=5)
            self.assertEqual(parsed.returncode, 0 if accepted else 1)

    async def test_command_count(self):
        for count in (64, 65):
            await self.check_scene(
                f"for i=1,{count} do lv.circle(0,0,1) end",
                "\n".join(["circle FFC24A 0 0 1"] * count),
                accepted=count == 64,
            )

    async def test_scene_bytes(self):
        label = "A" * 82
        prefix = "label FFC24A 0 0 20 "
        scene_head = (prefix + label + "\n") * 39 + prefix
        for size in (4096, 4097):
            tail = "A" * (size - len(scene_head))
            await self.check_scene(
                f"for i=1,39 do lv.label('{label}',0,0) end\nlv.label('{tail}',0,0)",
                scene_head + tail,
                accepted=size == 4096,
            )

    async def test_coordinates(self):
        for x, y, accepted in [
            (-320, -240, True),
            (639, 479, True),
            (-321, 0, False),
            (640, 0, False),
            (0, -241, False),
            (0, 480, False),
        ]:
            await self.check_scene(f"lv.rect({x},{y},1,1)", f"rect FFC24A {x} {y} 1 1", accepted=accepted)
            await self.check_scene(f"lv.line(0,0,{x},{y})", f"line FFC24A 0 0 {x} {y} 2", accepted=accepted)

    async def test_stroke_width(self):
        for width in (16, 17):
            await self.check_scene(f"lv.line(0,0,319,239,nil,{width})",
                                   f"line FFC24A 0 0 319 239 {width}", accepted=width == 16)

    async def test_label_bytes_and_font_size(self):
        for text, size, accepted in [
            ("•" * 32, 24, True),  # 96 UTF-8 bytes
            ("•" * 32 + "A", 24, False),
            ("OK", 16, True),
            ("OK", 18, False),
            ("OK", 20, True),
        ]:
            await self.check_scene(f"lv.label('{text}',0,0,{size})",
                                   f"label FFC24A 0 0 {size} {text}", accepted=accepted)

    async def test_animation_count(self):
        for count in (32, 33):
            await self.check_scene(
                f"local c=lv.circle(0,0,1)\nfor i=1,{count} do lv.anim(c,'x',0,10,500) end",
                "circle FFC24A 0 0 1\n" + "\n".join(["anim 0 x 0 10 500 ease_in_out once 0"] * count),
                accepted=count == 32,
            )

    async def test_animation_properties_and_timing(self):
        for lua, scene, accepted in [
            ("local r=lv.rect(0,0,10,10); lv.anim(r,'w',1,320,50,'linear','once',0)",
             "rect FFC24A 0 0 10 10\nanim 0 w 1 320 50 linear once 0", True),
            ("local r=lv.rect(0,0,10,10); lv.anim(r,'h',1,240,30000,'ease_in','loop',30000)",
             "rect FFC24A 0 0 10 10\nanim 0 h 1 240 30000 ease_in loop 30000", True),
            ("local c=lv.circle(0,0,5); lv.anim(c,'radius',1,160,500,'overshoot','pingpong',0)",
             "circle FFC24A 0 0 5\nanim 0 radius 1 160 500 overshoot pingpong 0", True),
            ("local g=lv.ring(0,0,5); lv.anim(g,'width',1,16,500,'bounce','once',0)",
             "ring FFC24A 0 0 5 2\nanim 0 width 1 16 500 bounce once 0", True),
            ("local l=lv.line(0,0,10,10); lv.anim(l,'x2',-320,639,500,'ease_out','once',0)",
             "line FFC24A 0 0 10 10 2\nanim 0 x2 -320 639 500 ease_out once 0", True),
            ("local l=lv.line(0,0,10,10); lv.anim(l,'y2',-240,479,500,'ease_in_out','once',0)",
             "line FFC24A 0 0 10 10 2\nanim 0 y2 -240 479 500 ease_in_out once 0", True),
            ("local c=lv.circle(0,0,5); lv.anim(c,'w',1,10,500)",
             "circle FFC24A 0 0 5\nanim 0 w 1 10 500 ease_in_out once 0", False),
            ("local r=lv.rect(0,0,10,10); lv.anim(r,'radius',1,10,500)",
             "rect FFC24A 0 0 10 10\nanim 0 radius 1 10 500 ease_in_out once 0", False),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,49)",
             "circle FFC24A 0 0 5\nanim 0 x 0 10 49 ease_in_out once 0", False),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,30001)",
             "circle FFC24A 0 0 5\nanim 0 x 0 10 30001 ease_in_out once 0", False),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,500,'linear','once',-1)",
             "circle FFC24A 0 0 5\nanim 0 x 0 10 500 linear once -1", False),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,500,'linear','once',30001)",
             "circle FFC24A 0 0 5\nanim 0 x 0 10 500 linear once 30001", False),
        ]:
            await self.check_scene(lua, scene, accepted=accepted)

    async def test_orbit_limits(self):
        for r, start, end, accepted in [
            (1, -3600, 3600, True),
            (320, 0, 360, True),
            (0, 0, 360, False),
            (321, 0, 360, False),
            (50, -3601, 0, False),
            (50, 0, 3601, False),
        ]:
            await self.check_scene(
                f"local c=lv.circle(0,0,5); lv.orbit(c,160,120,{r},{start},{end},1000)",
                f"circle FFC24A 0 0 5\norbit 0 160 120 {r} {start} {end} 1000 linear loop 0",
                accepted=accepted,
            )
