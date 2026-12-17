import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from stackchan.settings import Tools
from stackchan.tools import SHOW, Toolbox, dismiss_show
from stackchan.tools.show import ShowArgs, compile_scene


class ShowTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = SimpleNamespace(tools={SHOW}, sleep=False, call_tool=AsyncMock(return_value=True),
                                      rpc=AsyncMock(), note_activity=lambda: None)
        self.toolbox = Toolbox(self.device)
        self.tools = {tool.name: tool for tool in self.toolbox.langchain_tools()}

    def test_requires_setting_and_device_support(self):
        self.assertIn("show", self.tools)
        disabled = Toolbox(self.device, enabled=Tools(show=False))
        self.assertNotIn("show", {tool.name for tool in disabled.langchain_tools()})
        self.device.tools.clear()
        self.assertNotIn("show", {tool.name for tool in self.toolbox.langchain_tools()})
        for duration in [True, 0, 31, "5"]:
            with self.assertRaises(ValidationError):
                ShowArgs(code="lv.circle(10,10,5)", duration=duration)

    async def test_only_compiled_commands_reach_the_device(self):
        code = """
        lv.rect(0,0,320,240,"#111122")
        for i=1,2 do lv.circle(i*10, 10, 4) end
        lv.ring(160,120,90,"#99bbff",3)
        lv.line(0,0,319,math.sqrt(6))
        lv.label("Hello world", 5, 30)
        """
        result = await self.tools["show"].ainvoke({"code": code})
        self.assertTrue(result["success"])
        self.device.call_tool.assert_awaited_once_with(
            SHOW, duration=10, scene="rect 111122 0 0 320 240\ncircle FFC24A 10 10 4\ncircle FFC24A 20 10 4\n"
                                     "ring 99bbff 160 120 90 3\nline FFC24A 0 0 319 2 2\nlabel FFC24A 5 30 20 Hello world")

    async def test_native_animations_compile_after_shapes(self):
        code = """
        local bar = lv.rect(40, 180, 30, 10, "#4AD9FF")
        local dot = lv.circle(160, 120, 8)
        local hand = lv.line(160, 120, 160, 70, "#FFFFFF", 3)
        lv.anim(bar, "h", 10, 120, 800, "ease_out", "once", 100)
        lv.anim(dot, "radius", 6, 14, 600)
        lv.orbit(dot, 160, 120, 60, 0, 360, 3000)
        lv.orbit(hand, 160, 120, 50, -90, 270, 4000, "linear", "pingpong", 50)
        """
        self.assertEqual(
            await compile_scene(code),
            "rect 4AD9FF 40 180 30 10\n"
            "circle FFC24A 160 120 8\n"
            "line FFFFFF 160 120 160 70 3\n"
            "anim 0 h 10 120 800 ease_out once 100\n"
            "anim 1 radius 6 14 600 ease_in_out once 0\n"
            "orbit 1 160 120 60 0 360 3000 linear loop 0\n"
            "orbit 2 160 120 50 -90 270 4000 linear pingpong 50",
        )

    async def test_gateway_log_notes_each_drawing(self):
        code = "local dot = lv.circle(160,120,8)\nlv.rect(0,0,10,10)\nlv.anim(dot,'radius',6,14,600)"
        with self.assertLogs(level="INFO") as logs:
            await self.tools["show"].ainvoke({"code": code, "duration": 5})
            # A failed drawing is logged with the call by the conversation, not by the tool.
            result = await self.tools["show"].ainvoke({"code": "lv.rect(0,0,321,10)"})
        # The test loop's asyncio debug mode also logs the compiler subprocess.
        self.assertEqual([(r.levelname, r.getMessage()) for r in logs.records if r.name == "root"], [
            ("INFO", "Showing a drawing for 5 s: 2 shape(s), 1 animation(s)"),
        ])
        self.assertEqual(result, {"error": "drawing:1: lv.rect w: expected 1..320, got 321"})

    async def test_bad_script_cannot_send_partial_instructions(self):
        for code in [
            "while true do end", "local a='x' for i=1,25 do a=a..a end",
            "os.exit()", "io.open('file')", "python.eval('1')", "debug.sethook()", "require('io')",
            "load('return 1')()", "('a'):rep(100)", "lv.circle(0,0,0/0)", "lv.label('a\\nb',1,2)",
            "lv.circle(10,10,1,'#fff')", "lv.rect(0,0,321,10)", "lv.line(0,0,640,480)",
            "lv.label('text',1,1,42)", "for i=1,65 do lv.circle(i,10,3) end",
            "for i=1,64 do lv.label('" + "a"*80 + "',0,0) end",
        ]:
            with self.subTest(code=code):
                result = await self.tools["show"].ainvoke({"code": "lv.circle(1,1,1)\n" + code})
                self.assertIn("error", result)
        self.device.call_tool.assert_not_awaited()
        self.assertEqual(await compile_scene("lv.label('OK',0,0)"), "label FFC24A 0 0 20 OK")

    async def test_lua_helpers_leave_compiler_libraries_and_output_intact(self):
        code = """
        local labels = {}
        local function add(...)
            if type(select(1, ...)) == "number" then
                table.insert(labels, string.format("%d%%", select(1, ...)))
            end
        end
        add(80)
        print("progress")
        local x, y = table.unpack({5, 30})
        local text = table.concat(labels) .. " • 20°"
        math.floor, string.sub, table.concat = nil, nil, nil
        lv.label(text, x, y)
        """
        self.assertEqual(await compile_scene(code), "label FFC24A 5 30 20 80% • 20°")

    async def test_drawing_errors_point_to_the_call(self):
        for code, detail in [
            ("lv.circle(0,0,200)", "lv.circle radius: expected 1..160, got 200"),
            ("lv.rect(0,'top',10,10)", "lv.rect y: expected a number, got string"),
            ("lv.line(0,0,-321,20)", "lv.line x2: expected -320..639, got -321"),
            ("lv.ring(0,0,4,'red')", "lv.ring color: expected #RRGGBB"),
            ("lv.label('你好',0,0)",
             "lv.label text: unsupported character U+4F60 (use printable ASCII, degree sign or bullet)"),
            ("lv.anim(99,'x',0,10,500)", "lv.anim shape: expected a shape returned by lv.*"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'w',1,10,500)", "lv.anim prop: w is not valid for circle"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'scale',1,10,500)",
             "lv.anim prop: expected x, y, w, h, radius, width, x2 or y2"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'radius',1,200,500)", "lv.anim to: expected 1..160, got 200"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,20)", "lv.anim ms: expected 50..30000, got 20"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,500,'cubic')",
             "lv.anim ease: expected linear, ease_in, ease_out, ease_in_out, overshoot or bounce"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,500,'linear','forever')",
             "lv.anim mode: expected once, loop or pingpong"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,500,false)",
             "lv.anim ease: expected linear, ease_in, ease_out, ease_in_out, overshoot or bounce"),
            ("local c=lv.circle(0,0,5); lv.orbit(c,0,0,40,0,360,500,nil,false)",
             "lv.orbit mode: expected once, loop or pingpong"),
            ("local c=lv.circle(0,0,5); lv.anim(c,'x',0,10,500,nil,nil,false)",
             "lv.anim delay: expected a number, got boolean"),
            ("local c=lv.circle(0,0,5); lv.orbit(c,160,120,0,0,360,1000)",
             "lv.orbit radius: expected 1..320, got 0"),
            ("local c=lv.circle(0,0,5); for i=1,33 do lv.anim(c,'x',0,10,500) end",
             "lv.anim: at most 32 animations"),
        ]:
            with self.subTest(code=code):
                result = await self.tools["show"].ainvoke({"code": "\n\n\n" + code})
                self.assertEqual(result, {"error": "drawing:4: " + detail})
        self.device.call_tool.assert_not_awaited()

    async def test_tail_call_errors_do_not_blame_the_compiler(self):
        for code, error in [
            # A top-level tail call leaves no drawing frame to point at.
            ("\nreturn lv.circle(0,0,999)", "drawing: lv.circle radius: expected 1..160, got 999"),
            ("return lv.rect(0,'top',10,10)", "drawing: lv.rect y: expected a number, got string"),
            ("return lv.label('x',0,0,18)", "drawing: lv.label size: expected 16, 20 or 24"),
            ("local c=lv.circle(0,0,5); return lv.anim(c,'x',0,10,10)", "drawing: lv.anim ms: expected 50..30000, got 10"),
            ("local c=lv.circle(0,0,5); return lv.orbit(c,0,0,400,0,360,500)",
             "drawing: lv.orbit radius: expected 1..320, got 400"),
            # Inside a helper, the error points at the line that called the helper.
            ("local function dot(r) return lv.circle(0,0,r) end\n\ndot(999)",
             "drawing:3: lv.circle radius: expected 1..160, got 999"),
        ]:
            with self.subTest(code=code):
                with self.assertRaises(ValueError) as caught:
                    await compile_scene(code)
                self.assertEqual(str(caught.exception), error)

    async def test_compiler_crash_does_not_return_stderr_to_the_tool(self):
        for returncode, stderr in [
            (1, b"Traceback (most recent call last):\nModuleNotFoundError: No module named 'lupa'"),
            (2, b"python: can't open file '/path/to/_draw.py'"),
        ]:
            with self.subTest(returncode=returncode):
                proc = SimpleNamespace(returncode=returncode, communicate=AsyncMock(return_value=(b"", stderr)))
                with patch("stackchan.tools.show.asyncio.create_subprocess_exec", return_value=proc):
                    result = await self.tools["show"].ainvoke({"code": "lv.circle(2,2,2)"})
                self.assertEqual(result, {"error": "Drawing failed"})
        self.device.call_tool.assert_not_awaited()

    async def test_compiler_start_failure_returns_a_tool_error(self):
        with patch("stackchan.tools.show.asyncio.create_subprocess_exec", side_effect=OSError):
            result = await self.tools["show"].ainvoke({"code": "lv.circle(2,2,2)"})
        self.assertEqual(result, {"error": "Could not start the drawing compiler"})
        self.device.call_tool.assert_not_awaited()

    async def test_sleep_clears_once_without_waiting_for_event_reader(self):
        await self.tools["show"].ainvoke({"code": "lv.circle(2,2,2)"})
        await self.tools["sleep"].ainvoke({})
        await dismiss_show(self.toolbox)
        self.device.rpc.assert_awaited_once_with("tools/call", {"name": SHOW, "arguments": {"scene": "", "duration": 0}},
                                                wait_for_reply=False)

    async def test_abort_in_flight_can_dismiss_even_without_ack(self):
        self.device.call_tool.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.tools["show"].ainvoke({"code": "lv.circle(2,2,2)"})
        await dismiss_show(self.toolbox)
        self.device.rpc.assert_awaited_once()

    async def test_replacement_resets_expiry_and_rejection_preserves_it(self):
        with patch("stackchan.tools._show.monotonic", return_value=100) as clock:
            draw = self.tools["show"].ainvoke
            await draw({"code": "lv.circle(2,2,2)", "duration": 30})
            await draw({"code": "lv.circle(4,4,4)", "duration": 2})
            self.device.call_tool.return_value = False
            self.assertIn("error", await draw({"code": "lv.circle(6,6,6)"}))
            clock.return_value += 3
            await dismiss_show(self.toolbox)
            self.device.rpc.assert_not_awaited()

            self.device.call_tool.return_value = True
            await draw({"code": "lv.circle(4,4,4)", "duration": 2})
            self.device.call_tool.return_value = False
            await draw({"code": "lv.circle(6,6,6)"})
            await dismiss_show(self.toolbox)
            self.device.rpc.assert_awaited_once()

    async def test_lost_ack_does_not_shorten_previous_drawing(self):
        with patch("stackchan.tools._show.monotonic", return_value=100) as clock:
            await self.tools["show"].ainvoke({"code": "lv.circle(2,2,2)"})
            self.device.call_tool.side_effect = TimeoutError()
            result = await self.tools["show"].ainvoke({"code": "lv.circle(4,4,4)", "duration": 1})
            self.assertIn("error", result)
            clock.return_value += 2
            await dismiss_show(self.toolbox)
            self.device.rpc.assert_awaited_once()

    async def test_sleep_while_waiting_for_ack_does_not_rearm_cleanup(self):
        async def acknowledge(*args, **kwargs):
            await self.tools["sleep"].ainvoke({})
            return True

        self.device.call_tool.side_effect = acknowledge
        result = await self.tools["show"].ainvoke({"code": "lv.circle(2,2,2)"})
        self.assertEqual(result, {"error": "The drawing was dismissed"})
        await dismiss_show(self.toolbox)
        self.device.rpc.assert_awaited_once()
