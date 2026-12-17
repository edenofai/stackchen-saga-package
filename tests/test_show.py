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
