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
