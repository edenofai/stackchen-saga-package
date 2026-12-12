import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from stackchan.camera import CAMERA
from stackchan.realtime import Conversation
from stackchan.tools import HEAD, NATIVE_GESTURES, Toolbox
from stackchan.tools.express import GESTURE_MESSAGES


def expression(gesture=None, *, emotion=None):
    return json.dumps({name: value for name, value in {"emotion": emotion, "gesture": gesture}.items()
                       if value is not None})


class GestureTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = SimpleNamespace(tools={HEAD, CAMERA, *NATIVE_GESTURES.values()}, call_tool=AsyncMock(),
                                      rpc=AsyncMock(return_value={}))
        self.toolbox = Toolbox(self.device)

    def test_discovery(self):
        for capabilities in (set(), {HEAD}, set(NATIVE_GESTURES.values())):
            with self.subTest(capabilities=capabilities):
                self.device.tools = capabilities
                specs = {s["name"]: s["parameters"] for s in self.toolbox.specs()}
                self.assertEqual("turn_head" in specs, HEAD in capabilities)
                self.assertEqual(specs["express"]["required"], [])
                properties = specs["express"]["properties"]
                if capabilities.intersection(NATIVE_GESTURES.values()):
                    self.assertEqual(properties["gesture"]["enum"], list(NATIVE_GESTURES))
                else:
                    self.assertNotIn("gesture", properties)

    async def test_native_discovery_and_completion(self):
        for name, tool in NATIVE_GESTURES.items():
            with self.subTest(name=name):
                self.device.tools = {tool}
                spec = next(s for s in self.toolbox.specs() if s["name"] == "express")
                self.assertEqual(spec["parameters"]["properties"]["gesture"]["const"], name)
                self.device.call_tool.reset_mock()
                self.device.call_tool.side_effect = [{"state": "running"}, {"state": "running"}, {"state": "done"}]
                before = asyncio.get_running_loop().time()
                with patch("stackchan.tools._head.asyncio.sleep", new_callable=AsyncMock):
                    result, _ = await self.toolbox.call("express", expression(name))
                    # The reply goes on once the robot starts the gesture; the head stays taken until it ends.
                    self.assertEqual(self.device.call_tool.await_count, 1)
                    head = self.toolbox.ctx.head
                    self.assertTrue(head.lock.locked())
                    await asyncio.gather(*head.gestures)
                after = asyncio.get_running_loop().time()
                self.assertFalse(head.lock.locked())
                self.assertTrue(result["success"])
                self.assertGreaterEqual(head.still_at, before + head.GESTURE_SETTLE)
                self.assertLessEqual(head.still_at, after + head.GESTURE_SETTLE)
                start, *polls = self.device.call_tool.await_args_list
                self.assertEqual(start.args, (tool,))
                self.assertTrue(1 <= start.kwargs["id"] < 2**31)
                self.assertTrue(all(c.args == (tool,) and c.kwargs == {**start.kwargs, "action": "status"}
                                    for c in polls))
                self.device.rpc.assert_not_awaited()

    async def test_native_failure_settles_without_cancelling(self):
        head = self.toolbox.ctx.head
        head.GESTURE_POLL, head.HEAD_SETTLE = 0, 0.01
        before = asyncio.get_running_loop().time()
        self.device.call_tool.side_effect = [{"state": "limited"}]  # refused at the start: the model hears why
        result, _ = await self.toolbox.call("express", expression("nod"))
        self.assertIn("limited", result["error"])
        self.device.call_tool.side_effect = [{"state": "running"}, {"state": "missed_target"}]  # failed once under way
        result, _ = await self.toolbox.call("express", expression("nod"))
        self.assertTrue(result["success"])
        with self.assertLogs(level="WARNING") as logs:
            await asyncio.gather(*head.gestures)
        self.assertIn("missed_target", logs.output[0])
        self.assertGreaterEqual(head.still_at, before + head.HEAD_SETTLE)
        self.device.rpc.assert_not_awaited()

    async def test_native_cancellation_with_start_acknowledgement_pending(self):
        tool = NATIVE_GESTURES["shake_head"]
        started = asyncio.Event()
        async def pending(tool, **arguments):
            started.set()
            await asyncio.Future()
        self.device.call_tool.side_effect = pending
        task = asyncio.create_task(self.toolbox.call("express", expression("shake_head")))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        started = self.device.call_tool.await_args.kwargs
        self.device.rpc.assert_awaited_once_with("tools/call", {
            "name": tool, "arguments": {**started, "action": "cancel"}}, wait_for_reply=False)

    async def test_native_timeout_cancels_the_gesture(self):
        tool = NATIVE_GESTURES["nod"]
        head = self.toolbox.ctx.head
        head.GESTURE_TIMEOUT, head.HEAD_SETTLE = 0.02, 0
        async def silent(tool, **arguments):
            await asyncio.Future()
        self.device.call_tool.side_effect = silent  # never confirmed: the model hears it failed
        result, _ = await self.toolbox.call("express", expression("nod"))
        self.assertIn("did not acknowledge", result["error"])
        self.device.call_tool.side_effect = None
        self.device.call_tool.return_value = {"state": "running"}  # started but never finished: the reply goes on
        result, _ = await self.toolbox.call("express", expression("nod"))
        self.assertTrue(result["success"])
        with self.assertLogs(level="WARNING"):
            await asyncio.gather(*head.gestures)
        # Either way the robot is told to stop, in case the gesture is still running.
        starts = [c.kwargs for c in self.device.call_tool.await_args_list if "action" not in c.kwargs]
        self.assertEqual(self.device.rpc.await_args_list, [
            call("tools/call", {"name": tool, "arguments": {**start, "action": "cancel"}}, wait_for_reply=False)
            for start in starts])

    async def test_gesture_waits_for_look_but_photo_does_not(self):
        # The firmware takes a photo once the head stops, but would cut a look short to start a gesture.
        clock = asyncio.get_running_loop().time
        reads = []
        def gesture(tool, **arguments):
            reads.append(clock())
            return {"state": "done"}
        self.device.call_tool.side_effect = gesture
        self.device.camera = SimpleNamespace(take_photo=AsyncMock(return_value=b"jpeg"))
        head = self.toolbox.ctx.head
        head.HEAD_SETTLE = 0.05
        await self.toolbox.call("turn_head", '{"yaw":-20,"pitch":5}')
        still = head.still_at
        _, photo = await self.toolbox.call("take_photo", "{}")
        self.assertTrue(photo)
        self.assertLess(clock(), still)
        result, _ = await self.toolbox.call("express", expression("nod"))
        self.assertTrue(result["success"])
        self.assertGreaterEqual(reads[0], still - 0.001)

    async def test_invalid_arguments_and_missing_gestures_send_nothing(self):
        self.device.send = AsyncMock()
        for tool in ("express", "end_conversation"):
            result, _ = await self.toolbox.call(tool, "[]")
            self.assertIn("error", result)
        self.device.tools = {NATIVE_GESTURES["shake_head"]}
        result, _ = await self.toolbox.call("express", expression("nod", emotion="happy"))
        self.assertIn("error", result)
        self.device.send.assert_not_awaited()
        self.device.call_tool.assert_not_awaited()
        self.device.rpc.assert_not_awaited()

    async def test_realtime_abort_during_shake(self):
        moving = asyncio.Event()
        async def gesture(tool, **arguments):
            moving.set()
            return {"state": "running"}
        async def lookup(query):
            await asyncio.Future()  # a slow answer, which must not hold up the reader
        self.device.call_tool.side_effect = gesture
        self.device.send = self.device.stop = AsyncMock()
        self.toolbox.ctx.search = lookup
        api = SimpleNamespace(send_json=AsyncMock())
        conversation = Conversation(self.device, api, self.toolbox, "marin", "Test persona.")
        conversation.response_id = "reply"
        conversation.reply_in_flight = True
        calls = [{"call_id": "one", "name": "express", "arguments": expression("shake_head")},
                 {"call_id": "two", "name": "turn_head", "arguments": '{"yaw":-20,"pitch":5}'},
                 {"call_id": "three", "name": "search_web", "arguments": '{"query":"weather in Paris"}'}]
        async with asyncio.timeout(0.5):  # the queued look gives up without waiting for the shake to end
            task = asyncio.create_task(conversation.call_tools(calls))
            await moving.wait()
            await conversation.interrupt()
            self.assertFalse(await task)
        items = [c.args[0]["item"] for c in api.send_json.await_args_list if "item" in c.args[0]]
        # The shake had started, so its call had returned, and it runs to its end.
        self.assertEqual([(item["call_id"], json.loads(item["output"])) for item in items], [
            ("one", {"success": True, "message": GESTURE_MESSAGES["shake_head"]}),
            *((c["call_id"], {"error": "Interrupted by the user"}) for c in calls[1:]),
        ])
        self.device.rpc.assert_not_awaited()  # nothing stopped the shake, and the look never started

    async def test_movements_and_photo_take_turns_in_order(self):
        log = []
        async def gesture(tool, **arguments):
            log.append((tool, arguments.get("action", "start")))
            return {"state": "done" if "action" in arguments else "running"}
        async def look(method, params):
            log.append(params["name"])
            return {}
        async def photo(rpc):
            log.append(CAMERA)
            return b"jpeg"
        async def face(kind, emotion):
            await asyncio.sleep(0)  # a face send can yield under WebSocket backpressure
            log.append(emotion)
        self.device.call_tool.side_effect = gesture
        self.device.rpc.side_effect = look
        self.device.send = AsyncMock(side_effect=face)
        self.device.camera = SimpleNamespace(take_photo=AsyncMock(side_effect=photo))
        head = self.toolbox.ctx.head
        head.GESTURE_POLL = head.GESTURE_SETTLE = head.HEAD_SETTLE = 0.01
        calls = [("express", expression("nod", emotion="sad")), ("take_photo", "{}"),
                 ("turn_head", '{"yaw":-20,"pitch":5}'), ("express", expression("shake_head")),
                 ("express", expression(emotion="happy"))]
        async with asyncio.timeout(2):
            results = await asyncio.gather(*(self.toolbox.call(name, args) for name, args in calls))
            await asyncio.gather(*head.gestures)  # the shake's call returned once it started
        self.assertFalse([result for result, _ in results if "error" in result])
        nod, shake = NATIVE_GESTURES["nod"], NATIVE_GESTURES["shake_head"]
        self.assertLess(log.index("sad"), log.index((nod, "start")))
        self.assertLess(log.index("happy"), log.index((nod, "status")))  # a face doesn't wait its turn
        self.assertEqual([entry for entry in log if entry not in ("happy", "sad")],
                         [(nod, "start"), (nod, "status"), CAMERA, HEAD, (shake, "start"), (shake, "status")])

    async def test_realtime_calls_run_together(self):
        moving, release = asyncio.Event(), asyncio.Event()
        nod, shake = NATIVE_GESTURES["nod"], NATIVE_GESTURES["shake_head"]

        async def gesture(tool, **arguments):
            if tool == nod and "action" not in arguments:
                moving.set()
                await release.wait()
                return {"state": "running"}
            return {"state": "done"}

        head = self.toolbox.ctx.head
        head.GESTURE_POLL = head.GESTURE_SETTLE = 0
        self.device.call_tool.side_effect = gesture
        self.device.send = AsyncMock()
        api = SimpleNamespace(send_json=AsyncMock())
        conversation = Conversation(self.device, api, self.toolbox, "marin", "Test persona.")
        calls = [{"call_id": "nod", "name": "express", "arguments": expression("nod")},
                 {"call_id": "face", "name": "express", "arguments": expression(emotion="happy")},
                 {"call_id": "shake", "name": "express", "arguments": expression("shake_head")}]
        async with asyncio.timeout(2):
            task = asyncio.create_task(conversation.call_tools(calls))
            await moving.wait()
            self.device.send.assert_awaited_once_with("llm", emotion="happy")  # the face changes mid-nod
            self.assertEqual(self.device.call_tool.await_count, 1)
            release.set()
            self.assertTrue(await task)
        self.assertEqual([c.args[0] for c in self.device.call_tool.await_args_list], [nod, nod, shake])
        items = [c.args[0]["item"] for c in api.send_json.await_args_list if "item" in c.args[0]]
        self.assertEqual([(item["call_id"], json.loads(item["output"])) for item in items], [
            ("nod", {"success": True, "message": GESTURE_MESSAGES["nod"]}),
            ("face", {"sent": "happy", "message": "Your expression is now happy."}),
            ("shake", {"success": True, "message": GESTURE_MESSAGES["shake_head"]}),
        ])
