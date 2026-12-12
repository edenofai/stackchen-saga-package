import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from pydantic import ValidationError

from stackchan.camera import CAMERA
from stackchan.settings import Tools
from stackchan.tools import (
    ALL_DEVICE_TOOLS,
    HEAD,
    NATIVE_GESTURES,
    REGISTRY,
    Toolbox,
    express,
    tool_specs,
)


class ToolsArchitectureTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = SimpleNamespace(
            tools={HEAD, CAMERA, *NATIVE_GESTURES.values()},
            call_tool=AsyncMock(return_value={"state": "done"}),
            rpc=AsyncMock(return_value={"moved": True}),
            send=AsyncMock(),
            note_activity=lambda: None,
            goodbye=False,
            camera=SimpleNamespace(take_photo=AsyncMock(return_value=b"jpeg-bytes")),
        )
        self.prompts = {"personality": "Test persona."}
        self.search = AsyncMock(return_value={"answer": "Sunny.", "sources": []})

    async def test_expression_choices_follow_the_toggles_independently(self):
        for enabled, blocked in ((Tools(gestures=False), "gesture"), (Tools(show_emotion=False), "emotion")):
            with self.subTest(blocked=blocked):
                toolbox = Toolbox(self.device, self.prompts, self.search, enabled=enabled)
                self.assertEqual(toolbox.specs(), tool_specs(device_tools=ALL_DEVICE_TOOLS, enabled=enabled))
                args = {"emotion": "happy", "gesture": "nod"}
                bound = next(tool for tool in toolbox.langchain_tools() if tool.name == "express")
                with self.assertRaisesRegex(ValidationError, blocked):
                    await bound.ainvoke(args)
                result, _ = await toolbox.call("express", json.dumps(args))
                self.assertIn(blocked, result["error"])

        toolbox = Toolbox(self.device, self.prompts, enabled=Tools(gestures=False, show_emotion=False))
        self.assertNotIn("express", [tool.name for tool in toolbox.langchain_tools()])
        self.device.call_tool.assert_not_awaited()
        self.device.send.assert_not_awaited()

    async def test_expression_actions_and_lookup_bookkeeping(self):
        toolbox = Toolbox(self.device, self.prompts)
        toolbox.ctx.looked_up = True
        tool = next(tool for tool in toolbox.langchain_tools() if tool.name == "express")

        empty_call, _ = await toolbox.call("express", "{}")
        self.assertEqual(await tool.ainvoke({}), empty_call)
        self.assertIn("error", empty_call)
        self.device.call_tool.assert_not_awaited()
        self.device.send.assert_not_awaited()

        result = await tool.ainvoke({"gesture": "nod"})
        self.assertEqual(result, {"success": True, "message": express.GESTURE_MESSAGES["nod"]})
        self.device.send.assert_not_awaited()
        self.assertTrue(toolbox.ctx.looked_up)
        self.assertEqual(toolbox.ctx.faces, 0)

        result = await tool.ainvoke({"emotion": "neutral", "gesture": "shake_head"})
        self.assertEqual(result, {"sent": "neutral", "success": True,
                                  "message": "Your expression is now neutral. You started shaking your head."})
        self.device.send.assert_awaited_once_with("llm", emotion="neutral")
        self.assertEqual([c.args[0] for c in self.device.call_tool.await_args_list], list(NATIVE_GESTURES.values()))
        self.assertFalse(toolbox.ctx.looked_up)
        self.assertEqual(toolbox.ctx.faces, 1)

    async def test_expression_reports_face_when_gesture_fails(self):
        toolbox = Toolbox(self.device, self.prompts)
        self.device.call_tool.side_effect = TimeoutError()
        result, _ = await toolbox.call("express", '{"emotion":"sad","gesture":"nod"}')
        self.assertEqual(result, {
            "sent": "sad", "message": "Your expression is now sad.",
            "error": "Your body did not acknowledge the requested action in time",
        })

    async def test_disabled_tools_are_omitted_and_reject_calls(self):
        enabled = Tools(search_web=False, take_photo=False, end_conversation=False)
        toolbox = Toolbox(self.device, self.prompts, self.search, enabled=enabled)
        names = [tool.name for tool in toolbox.langchain_tools()]
        self.assertEqual(names, ["express", "turn_head", "stay_quiet"])

        self.assertEqual(toolbox.instructions(), "Test persona.")

        for name, args in (("search_web", '{"query":"hi"}'), ("take_photo", "{}"), ("end_conversation", "{}")):
            result, _ = await toolbox.call(name, args)
            self.assertIn("error", result)
        self.search.assert_not_awaited()
        self.device.camera.take_photo.assert_not_awaited()
        self.assertFalse(self.device.goodbye)

    async def test_validation_errors_report_invalid_fields(self):
        toolbox = Toolbox(self.device, self.prompts, self.search)
        for name, args, expected in (
            ("turn_head", '{"yaw": 0, "pitch": 99}', "pitch"),
            ("turn_head", '{"yaw": true, "pitch": 20}', "yaw"),
            ("turn_head", '{"yaw": -129, "pitch": 5}', "yaw"),
            ("express", '{"emotion": "confused", "gesture": "nod"}', "emotion"),
            ("express", '{"emotion": "happy", "gesture": "spin"}', "gesture"),
            ("express", '{"emotion": "keep", "gesture": "nod"}', "emotion"),
            ("express", '{"emotion": "happy", "gesture": "none"}', "gesture"),
            ("express", '{"emotion": null, "gesture": "nod"}', "emotion"),
            ("express", '{"emotion": "happy", "gesture": "nod", "speed": "fast"}', "speed"),
            ("take_photo", '{"yaw": 30}', "yaw"),
        ):
            with self.subTest(name=name, args=args):
                result, _ = await toolbox.call(name, args)
                self.assertIn("error", result)
                self.assertIn(expected, result["error"])
        self.device.rpc.assert_not_awaited()
        self.device.call_tool.assert_not_awaited()
        self.device.send.assert_not_awaited()

    async def test_search_forwards_trimmed_queries_to_the_provider(self):
        toolbox = Toolbox(self.device, self.prompts, self.search)
        for query in ("   ", "  " + "x" * 401 + "  "):
            result, _ = await toolbox.call("search_web", json.dumps({"query": query}))
            self.assertEqual(result, {"answer": "Sunny.", "sources": [], "message": "You searched the web."})
            self.search.assert_awaited_with(query.strip())

    async def test_device_errors_return_structured_error_via_langchain_ainvoke(self):
        toolbox = Toolbox(self.device, self.prompts, self.search)
        look_tool = {t.name: t for t in toolbox.langchain_tools()}["turn_head"]

        rejected = {"isError": True, "content": [{"type": "text", "text": "Move rejected"}]}
        self.device.rpc.return_value = rejected
        self.assertEqual(await look_tool.ainvoke({"yaw": 0, "pitch": 20}), rejected)

        self.device.rpc.side_effect = TimeoutError()
        self.assertEqual(
            await look_tool.ainvoke({"yaw": 0, "pitch": 20}),
            {"error": "Your body did not acknowledge the requested action in time"},
        )

        self.device.rpc.side_effect = ValueError("bad angle")
        self.assertEqual(await look_tool.ainvoke({"yaw": 0, "pitch": 20}), {"error": "bad angle"})

        # CancelledError must still unwind cleanly on aborts.
        self.device.rpc.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await look_tool.ainvoke({"yaw": 0, "pitch": 20})

    def test_registry_settings_match_settings_model(self):
        self.assertEqual({entry.setting for entry in REGISTRY}, set(Tools.model_fields) - {"show_emotion", "gestures"})

    def test_all_optional_tools_disabled_keeps_stay_quiet(self):
        disabled = Tools(**dict.fromkeys(Tools.model_fields, False))
        toolbox = Toolbox(self.device, self.prompts, self.search, enabled=disabled)
        self.assertEqual([tool.name for tool in toolbox.langchain_tools()], ["stay_quiet"])
        self.assertEqual([tool["name"] for tool in tool_specs(device_tools=ALL_DEVICE_TOOLS, enabled=disabled)],
                         ["stay_quiet"])

    async def test_failed_take_photo_clears_previous_turns_photo(self):
        toolbox = Toolbox(self.device, self.prompts, self.search)
        photo_tool = {t.name: t for t in toolbox.langchain_tools()}["take_photo"]

        # Turn 1 succeeds and stores latest_photo.
        first = await photo_tool.ainvoke({})
        self.assertEqual(first, {"success": True, "message": "You captured a new photo."})
        self.assertTrue(toolbox.ctx.latest_photo.startswith("data:image/jpeg;base64,"))

        # Turn 2 fails: stale Turn 1 photo must be cleared so middleware doesn't attach it to the error.
        toolbox.begin_turn()
        self.device.camera.take_photo.side_effect = TimeoutError()
        failed = await photo_tool.ainvoke({})
        self.assertIn("error", failed)
        self.assertIsNone(toolbox.ctx.latest_photo)


if __name__ == "__main__":
    unittest.main()
