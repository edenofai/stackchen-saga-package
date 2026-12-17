import asyncio
import base64
import itertools
import json
import os
import struct
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from aiohttp import FormData, WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer
from langchain_core.messages import ToolMessage
from yarl import URL
import opuslib_next as opus

from stackchan import llm, tools, visemes
from stackchan.audio import FRAME_BYTES, RATE, SAMPLES
from stackchan.camera import CAMERA
from stackchan.local import Local, agent, search as local_search
from stackchan.local.sentences import split
from stackchan.local.speech import kokoro_voice
from stackchan.local.vad import Endpointer, FRAME_BYTES as VAD_FRAME
from stackchan.server import make_app
from stackchan.settings import settings
from stackchan.tools import HEAD, NATIVE_GESTURES
from support import FakeSpeech, call, make_people, make_prompts, sse, unstamped


class LocalTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(mock.patch.object(settings.speech, "show_speech_bubble", False))
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop("TAVILY_API_KEY", None)
        self.memory = Path(self.enterContext(tempfile.TemporaryDirectory())) / "memory.sqlite"
        self.requests, self.replies, self.rpcs = [], [], []
        self.model_lists = 0  # how often the bridge asked for the model list

        async def models(request):
            self.model_lists += 1
            return web.json_response({"object": "list", "data": [
                {"id": "test-model", "object": "model"}, {"id": "text-embedding-test", "object": "model"}]})

        async def completions(request):
            self.requests.append(await request.json())
            reply = self.replies.pop(0)
            if isinstance(reply, int):  # an HTTP error, as when no model is loaded
                return web.json_response({"error": {"message": "No models loaded"}}, status=reply)
            if isinstance(reply, str):
                return web.json_response({"id": "battery", "model": "test-model", "object": "chat.completion",
                                          "created": 1, "choices": [{"index": 0, "finish_reason": "stop",
                                          "message": {"role": "assistant", "content": reply}}]})
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            for chunk in reply:
                await response.write(f"data: {json.dumps(chunk)}\n\n".encode())
            await response.write(b"data: [DONE]\n\n")
            return response

        server = web.Application()
        server.router.add_get("/v1/models", models)
        server.router.add_post("/v1/chat/completions", completions)
        mock_server = TestServer(server)
        await mock_server.start_server()
        self.addAsyncCleanup(mock_server.close)
        self.speech = FakeSpeech()
        self.base_url = str(mock_server.make_url("/v1"))
        self.enterContext(self.saved(provider="local", base_url=self.base_url, local_model="test-model", reasoning="low"))
        self.enterContext(mock.patch.object(settings.tools, "search_provider", "duckduckgo"))
        self.prompts = make_prompts(self)
        self.people = make_people(self)
        self.backend = Local(self.speech, self.prompts, self.memory, self.people)
        self.client = TestClient(TestServer(make_app("robot-secret", self.backend)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def saved(self, **changes):
        """settings.llm as the console's save leaves it, while the bridge runs."""
        return mock.patch.object(settings, "llm", settings.llm.model_copy(update=changes))

    async def test_battery_reminder_without_voice_session(self):
        headers = {"Device-Id": "robot-1", "Authorization": "Bearer robot-secret"}
        self.assertEqual((await self.client.get("/xiaozhi/battery/19")).status, 401)
        for level in ("21", "-1", "unknown"):
            self.assertEqual((await self.client.get("/xiaozhi/battery/" + level, headers=headers)).status, 400)
        for robot, level, word, joke, previous in [
            ("robot-1", 20, "twenty", "Aborted.", "(first reminder)"),
            ("robot-1", 19, "nineteen", "First joke.", "(first reminder)"),
            ("robot-1", 10, "ten", "New joke.", "First joke."),
            ("robot-1", 5, "five", "Final joke.", "New joke."),
            ("robot-2", 8, "eight", "Already low.", "(first reminder)"),
            ("robot-2", 0, "zero", "Last call.", "Already low."),
        ]:
            headers["Device-Id"] = robot
            self.replies.append(f"I have <battery_level> battery left. {joke}")
            response = await self.client.get(f"/xiaozhi/battery/{level}", headers=headers)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.content_type, "audio/ogg")
            audio = await response.read()
            self.assertTrue(audio.startswith(b"OggS"))
            self.assertIn(b"OpusHead", audio)
            self.assertEqual(self.speech.spoken[-1], (f"I have {word} percent battery left. {joke}", "english"))
            instructions, facts = (message["content"] for message in self.requests[-1]["messages"])
            self.assertIn("<battery_level>", instructions)
            self.assertNotRegex(facts, r"\d|percent")  # a level the model sees replaces the placeholder
            self.assertIn(previous, facts)
        self.prompts.file("low-battery").write_text("Custom low-battery prompt with <battery_level>.\n",
                                                    encoding="utf-8")
        self.replies.append("I have <battery_level> battery left. Recharge me.")
        response = await self.client.get("/xiaozhi/battery/5", headers=headers)
        self.assertEqual(response.status, 200)
        self.assertTrue(self.requests[-1]["messages"][0]["content"].startswith(
            "Custom low-battery prompt with <battery_level>."))
        async with self.backend.memory.conn.execute("SELECT COUNT(*) FROM robots") as rows:
            self.assertEqual(await rows.fetchone(), (0,))

    async def test_battery_reminder_rejects_malformed_placeholder_before_synthesis(self):
        headers = {"Device-Id": "robot-1", "Authorization": "Bearer robot-secret"}
        for line in (
            "I have twenty percent battery left. Plug me in.",
            "I have <battery_level> battery left. Repeating: <battery_level>.",
            "Nice thumbs! I have <battery_level> battery left.",
            "I have twenty percent or <battery_level> battery left. Plug me in.",
        ):
            with self.subTest(line=line), self.assertLogs(level="ERROR"):
                self.replies.append(line)
                response = await self.client.get("/xiaozhi/battery/5?played=0", headers=headers)
                self.assertEqual(response.status, 503)
                self.assertFalse(self.speech.spoken)
        self.replies.append("I have <battery_level> battery left. Try that charger.")
        response = await self.client.get("/xiaozhi/battery/5?played=0", headers=headers)
        self.assertEqual(response.status, 200)
        self.assertEqual(self.speech.spoken, [("I have five percent battery left. Try that charger.", "english")])

    async def test_battery_reminder_defers_to_new_conversation(self):
        device, _ = await self.connect([])
        headers = {"Device-Id": "robot-1", "Authorization": "Bearer robot-secret"}
        response = await self.client.get("/xiaozhi/battery/19", headers=headers)
        self.assertEqual(response.status, 409)
        self.assertFalse(self.requests)
        await device.close()

    async def test_previous_battery_complaint_advances_only_after_playback(self):
        headers = {"Device-Id": "robot-1", "Authorization": "Bearer robot-secret"}
        for level, played, line, previous in [
            (10, 0, "Interrupted.", "(first reminder)"),
            (11, 0, "Heard this time.", "(first reminder)"),
            (5, 1, "Discarded.", "Heard this time."),
            (5, 1, "Final joke.", "Heard this time."),
            (20, 2, "Recharged.", "Final joke."),
            (8, 0, "Rebooted.", "(first reminder)"),
        ]:
            self.replies.append(f"I have <battery_level> battery left. {line}")
            response = await self.client.get(f"/xiaozhi/battery/{level}?played={played}", headers=headers)
            self.assertEqual(response.status, 200)
            self.assertTrue((await response.read()).startswith(b"OggS"))
            facts = self.requests[-1]["messages"][-1]["content"]
            retired = previous if previous.startswith("(") else f"I have <battery_level> battery left. {previous}"
            self.assertEqual(facts, f"Previous line to retire: {retired}")

    async def test_battery_request_in_flight_yields_to_conversation(self):
        headers = {"Device-Id": "robot-1", "Authorization": "Bearer robot-secret"}
        started, finish = asyncio.Event(), asyncio.Event()

        async def generate(*args):
            started.set()
            await finish.wait()
            return "Nineteen percent. Plug me in.", bytes(FRAME_BYTES)

        with mock.patch.object(self.backend, "battery_speech", generate):
            pending = asyncio.ensure_future(self.client.get("/xiaozhi/battery/19", headers=headers))
            await asyncio.wait_for(started.wait(), timeout=3)
            self.assertEqual((await self.client.get("/xiaozhi/battery/19", headers=headers)).status, 409)
            device, _ = await self.connect([])
            finish.set()
            self.assertEqual((await pending).status, 409)
            await device.close()

    async def connect(self, tools, device_id="robot-1", *, robot_timezone=None, **features):
        device = await self.client.ws_connect("/xiaozhi/ws", headers={
            "Authorization": "Bearer robot-secret", "Device-Id": device_id})
        await device.send_json({"type": "hello", "transport": "websocket", "version": 3,
                                "audio_params": {"format": "opus", "channels": 1, "sample_rate": 16000},
                                **({"timezone": robot_timezone} if robot_timezone is not None else {}),
                                "features": {"mcp": True, **features}})
        self.hello = await device.receive_json()
        self.assertEqual(self.hello["audio_params"]["sample_rate"], 24000)
        init = (await device.receive_json())["payload"]
        await device.send_json({"type": "mcp", "payload": {"id": init["id"], "result": {}}})
        listing = (await device.receive_json())["payload"]
        await device.send_json({"type": "mcp", "payload": {"id": listing["id"], "result": {
            "tools": [{"name": name} for name in tools]}}})
        return device, init["params"]["capabilities"]["vision"]

    async def say(self, device, transcript):
        """Push-to-talk one utterance; the fake ASR hears the transcript."""
        self.speech.transcripts.append(transcript)
        mic = opus.Encoder(16000, 1, "voip")
        await device.send_json({"type": "listen", "state": "start", "mode": "manual"})
        for _ in range(5):
            packet = mic.encode(bytes(1920), 960)
            await device.send_bytes(struct.pack("!BBH", 0, 0, len(packet)) + packet)
        await device.send_json({"type": "listen", "state": "stop"})

    async def reply(self, device, on_rpc=None):
        """Collect device messages until StackChan stops talking; on_rpc answers device tool calls."""
        events, frames = [], 0
        while True:
            message = await device.receive()
            if message.type == WSMsgType.BINARY:
                frames += 1
                continue
            event = message.json()
            if event["type"] == "mcp":
                self.rpcs.append(event["payload"]["params"])
                result = await on_rpc(event["payload"]) if on_rpc else {"moved": True}
                await device.send_json({"type": "mcp", "payload": {"id": event["payload"]["id"], "result": result}})
            events.append((event["type"], event.get("state") or event.get("text") or event.get("emotion")))
            if event == {**event, "type": "tts", "state": "stop"}:
                return events, frames

    async def test_show_during_spoken_reply(self):
        async def acknowledge(payload):
            return {"content": [{"type": "text", "text": "true"}]}

        async with asyncio.timeout(10):
            device, _ = await self.connect([tools.SHOW])
            self.replies = [sse(call("show", {"code": "lv.circle(160,120,50)", "duration": 7}),
                                call("speak", {"text": "A circle."}, index=1), finish="tool_calls")]
            await self.say(device, "Show me a circle.")
            events, frames = await self.reply(device, acknowledge)
            self.assertEqual(self.rpcs, [{"name": tools.SHOW, "arguments": {
                "scene": "circle FFC24A 160 120 50", "duration": 7}}])
            self.assertIn(("mcp", None), events)
            self.assertGreater(frames, 0)
            self.assertEqual(self.speech.spoken, [("A circle.", "english")])
            await device.close()

    async def test_silent_show_and_abort(self):
        finish_cleanup = asyncio.Event()

        async def close_interrupted_calls(*args):
            await finish_cleanup.wait()

        self.enterContext(mock.patch("stackchan.local.backend.agent.close_interrupted_calls",
                                     side_effect=close_interrupted_calls))
        async with asyncio.timeout(10):
            device, _ = await self.connect([tools.SHOW])
            self.replies = [sse(call("show", {"code": "lv.label('Hi',30,60)"}),
                                call("stay_quiet", {}, index=1), finish="tool_calls"),
                            sse({"content": "Hi."})]
            await self.say(device, "Show Hi silently.")
            request = (await device.receive_json())["payload"]
            self.assertEqual(request["params"], {"name": tools.SHOW, "arguments": {
                "scene": "label FFC24A 30 60 20 Hi", "duration": 10}})
            try:
                await device.send_json({"type": "abort"})
                clear = (await device.receive_json())["payload"]
                self.assertEqual(clear["params"], {"name": tools.SHOW, "arguments": {"scene": "", "duration": 0}})
            finally:
                finish_cleanup.set()
            self.assertEqual(self.speech.spoken, [])
            await device.close()

    async def test_tools_streamed_speech_and_memory(self):
        clock = self.enterContext(mock.patch("stackchan.device.datetime"))
        clock.now.return_value = datetime(2026, 12, 9, 16, tzinfo=timezone.utc)
        async with asyncio.timeout(10):
            device, _ = await self.connect([HEAD], robot_timezone="CST-8")
            self.replies = [
                sse({"role": "assistant", "content": "Hi there!"}, call("express", {"emotion": "happy"}),
                    call("turn_head", {"yaw": -20, "pitch": 10}, index=1), finish="tool_calls"),
                sse({"content": "I looked "}, {"content": "**left**."}),
            ]
            await self.say(device, "Hello! Look left.")
            events, frames = await self.reply(device)
            self.assertEqual(events[:2], [("stt", "Hello! Look left."), ("tts", "start")])
            # The greeting plays while the face changes and the head turns.
            self.assertEqual(sorted(events[2:-1]), [("llm", "happy"), ("mcp", None)])
            self.assertEqual(events[-1], ("tts", "stop"))
            self.assertEqual(self.speech.spoken, [("Hi there!", "english"), ("I looked left.", "english")])
            self.assertEqual(frames, 4)
            self.assertEqual(self.rpcs, [{"name": HEAD, "arguments": {"yaw": -20, "pitch": 10, "speed": 150}}])

            first, second = self.requests
            self.assertEqual(first["model"], "test-model")  # from the model setting
            self.assertEqual(first["reasoning_effort"], "low")  # from the reasoning setting
            self.assertEqual([t["function"]["name"] for t in first["tools"]],
                             ["express", "sleep", "search_web", "turn_head", "speak", "stay_quiet"])
            system = first["messages"][0]["content"]
            self.assertEqual(system, self.prompts["personality"])
            # The time goes with what was said, so the system prompt, and the model server's cache, stay the same.
            self.assertEqual(first["messages"][-1]["content"],
                             "[Local time: 2026-12-10 12:00AM]\nHeard: Hello! Look left.")
            self.assertEqual(second["messages"][0]["content"], system)
            results = [(m["role"], json.loads(m["content"])) for m in second["messages"][-2:]]
            self.assertEqual(results, [
                ("tool", {"sent": "happy", "message": tools.express.FACE_MESSAGE.format(emotion="happy")}),
                ("tool", {"moved": True, "message": tools.head.TURN_HEAD_SUCCESS_MESSAGE.format(yaw=-20, pitch=10)}),
            ])
            await device.close()

            # A new connection from the same robot remembers the conversation.
            device, _ = await self.connect([HEAD], robot_timezone="EST5")
            self.replies = [sse({"content": "You said hello."})]
            await self.say(device, "What did I say?")
            await self.reply(device)
            history = [(m["role"], m.get("content")) for m in self.requests[2]["messages"]]
            self.assertEqual(history[0], ("system", system))
            self.assertIn(("user", "[Local time: 2026-12-10 12:00AM]\nHeard: Hello! Look left."), history)
            self.assertIn(("assistant", "I looked **left**."), history)
            self.assertEqual(history[-1], ("user", "[Local time: 2026-12-09 11:00AM]\nHeard: What did I say?"))
            await device.close()

            # After five minutes away the robot has slept, and it wakes to a blank conversation.
            with mock.patch("stackchan.local.backend.SLEEP", 0):
                device, _ = await self.connect([HEAD])
                self.replies = [sse({"content": "This is our first chat."})]
                await self.say(device, "What did I say?")
                await self.reply(device)
            self.assertEqual([(m["role"], unstamped(m["content"])) for m in self.requests[3]["messages"][1:]],
                             [("user", "Heard: What did I say?")])
            await device.close()

    async def test_conversation_survives_bridge_restart(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([])
            await device.close()
            await self.client.close()  # the old bridge exits
            restarted = Local(self.speech, self.prompts, self.memory, self.people)
            await restarted.start()
            self.addAsyncCleanup(restarted.stop)
            self.assertEqual(await restarted.wake("robot-1"), "robot-1#1")

    async def test_nod_then_shake_in_one_reply(self):
        running = set()
        async def robot(rpc):  # like the firmware, which refuses a gesture while another runs
            tool, arguments = rpc["params"]["name"], rpc["params"]["arguments"]
            if arguments.get("action") == "status":
                running.discard(tool)
                state = "done"
            elif running:
                state = "busy"
            else:
                running.add(tool)
                state = "running"
            return {"content": [{"type": "text", "text": json.dumps({"state": state})}]}

        async with asyncio.timeout(10):
            device, _ = await self.connect(list(NATIVE_GESTURES.values()))
            self.replies = [sse(call("express", {"gesture": "nod"}, call_id="call-nod"),
                                call("express", {"gesture": "shake_head"}, index=1,
                                     call_id="call-shake_head"), finish="tool_calls"),
                            sse({"content": "Done."})]
            await self.say(device, "Nod, then shake your head.")
            with mock.patch.object(tools.HeadController, "GESTURE_POLL", 0.01):
                await self.reply(device, robot)
            expression = next(t["function"] for t in self.requests[0]["tools"] if t["function"]["name"] == "express")
            self.assertFalse(expression["parameters"].get("required"))
            self.assertEqual(expression["parameters"]["properties"]["gesture"]["enum"], ["nod", "shake_head"])
            self.assertEqual([name for name, _ in itertools.groupby(rpc["name"] for rpc in self.rpcs)],
                             [NATIVE_GESTURES["nod"], NATIVE_GESTURES["shake_head"]])
            results = [m for m in self.requests[1]["messages"] if m["role"] == "tool"]
            self.assertEqual([(m["tool_call_id"], json.loads(m["content"])) for m in results], [
                ("call-nod", {"success": True, "message": tools.express.GESTURE_MESSAGES["nod"]}),
                ("call-shake_head", {"success": True, "message": tools.express.GESTURE_MESSAGES["shake_head"]}),
            ])
            await device.close()

    async def test_native_gesture_abort_before_start_acknowledgement(self):
        async with asyncio.timeout(10):
            name = "self.robot.nod"
            self.enterContext(mock.patch("stackchan.tools._head.secrets.randbelow", side_effect=[321, 654]))
            device, _ = await self.connect([name])
            self.replies = [sse(call("express", {"gesture": "nod"}), finish="tool_calls")]
            await self.say(device, "Nod.")
            self.assertEqual((await device.receive_json())["type"], "stt")
            self.assertEqual((await device.receive_json())["state"], "start")
            start = (await device.receive_json())["payload"]
            self.assertEqual(start["params"]["name"], name)
            await device.send_json({"type": "abort"})
            cancel = (await device.receive_json())["payload"]
            self.assertEqual(cancel["params"], {"name": name, "arguments": {
                **start["params"]["arguments"], "action": "cancel"}})
            self.assertNotEqual(start["id"], cancel["id"])
            self.assertEqual((await asyncio.wait_for(device.receive_json(), 2))["state"], "stop")
            # A subsequent turn can run even if the interrupted requests reply late.
            for rpc in (start, cancel):
                await device.send_json({"type": "mcp", "payload": {"id": rpc["id"], "result": {}}})
            self.replies = [sse(call("express", {"gesture": "nod"}), finish="tool_calls"), sse({"content": "Done."})]
            await self.say(device, "Nod again.")
            async def robot(rpc):
                args = rpc["params"]["arguments"]
                self.assertNotEqual(args["id"], start["params"]["arguments"]["id"])
                state = "done" if args.get("action") == "status" else "running"
                return {"content": [{"type": "text", "text": json.dumps({"state": state})}]}
            await self.reply(device, robot)
            # The reply needn't wait for the nod. The bridge checks on it until it ends, answered here if still due.
            while len(self.rpcs) < 2:
                rpc = (await device.receive_json())["payload"]
                self.rpcs.append(rpc["params"])
                await device.send_json({"type": "mcp", "payload": {"id": rpc["id"], "result": await robot(rpc)}})
            self.assertEqual([rpc["name"] for rpc in self.rpcs], [name, name])
            self.assertEqual(self.rpcs[1]["arguments"]["action"], "status")
            await device.close()

    async def test_interrupted_tool_call_is_closed_in_memory(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([HEAD])
            self.replies = [sse({"role": "assistant"}, call("turn_head", {"yaw": 30, "pitch": 40}), finish="tool_calls")]
            await self.say(device, "Look right.")
            self.assertEqual((await device.receive_json())["type"], "stt")
            self.assertEqual((await device.receive_json())["state"], "start")
            self.assertEqual((await device.receive_json())["payload"]["params"]["name"], HEAD)  # never answered
            await device.send_json({"type": "abort"})
            self.assertEqual((await device.receive_json())["state"], "stop")

            self.replies = [sse({"content": "Okay."})]
            await self.say(device, "Never mind.")
            await self.reply(device)
            messages = self.requests[1]["messages"]
            self.assertEqual(messages[-3]["tool_calls"][0]["function"]["name"], "turn_head")
            self.assertEqual((messages[-2]["role"], messages[-2]["content"]), ("tool", "Interrupted by the user."))
            self.assertEqual((messages[-1]["role"], unstamped(messages[-1]["content"])), ("user", "Heard: Never mind."))
            await device.close()

    async def test_abort_mid_batch_keeps_finished_results(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([HEAD, CAMERA])
            self.replies = [sse({"role": "assistant"}, call("turn_head", {"yaw": 30, "pitch": 40}),
                                call("take_photo", {}, index=1), finish="tool_calls")]
            await self.say(device, "Look right. What do you see?")
            self.assertEqual((await device.receive_json())["type"], "stt")
            self.assertEqual((await device.receive_json())["state"], "start")
            look = (await device.receive_json())["payload"]
            await device.send_json({"type": "mcp", "payload": {"id": look["id"], "result": {"moved": True}}})
            self.assertEqual((await device.receive_json())["payload"]["params"]["name"], CAMERA)  # never answered
            await device.send_json({"type": "abort"})
            self.assertEqual((await device.receive_json())["state"], "stop")

            self.replies = [sse({"content": "Okay."})]
            await self.say(device, "Never mind.")
            await self.reply(device)
            messages = self.requests[1]["messages"]
            self.assertEqual([c["id"] for c in messages[-4]["tool_calls"]], ["call-turn_head", "call-take_photo"])
            look_result, photo_result = messages[-3:-1]
            self.assertEqual(look_result["tool_call_id"], "call-turn_head")
            self.assertEqual(json.loads(look_result["content"]), {
                "moved": True, "message": tools.head.TURN_HEAD_SUCCESS_MESSAGE.format(yaw=30, pitch=40),
            })
            self.assertEqual((photo_result["tool_call_id"], photo_result["content"]),
                             ("call-take_photo", "Interrupted by the user."))
            self.assertEqual((messages[-1]["role"], unstamped(messages[-1]["content"])), ("user", "Heard: Never mind."))
            await device.close()

    async def test_photo_is_shown_but_not_stored(self):
        async with asyncio.timeout(10):
            device, vision = await self.connect([HEAD, CAMERA])
            jpeg = b"\xff\xd8\xff\xe0local-photo\xff\xd9"
            url = URL(vision["url"])
            self.assertEqual(url.port, self.client.server.port)
            auth = {"Authorization": "Bearer " + vision["token"]}
            self.assertEqual((await self.client.post(url.path, headers=auth)).status, 409)

            async def upload(question, image, headers):
                form = FormData()
                form.add_field("question", question)
                form.add_field("file", image, filename="camera.jpg", content_type="image/jpeg")
                return await self.client.post(url.path, data=form, headers=headers, chunked=True)

            async def robot(rpc):
                if rpc["params"]["name"] == HEAD:
                    return {"moved": True}
                question = rpc["params"]["arguments"]["question"]
                self.assertEqual((await upload(question, jpeg, {})).status, 401)
                self.assertEqual((await upload("old capture", jpeg, auth)).status, 409)
                self.assertEqual((await upload(question, b"invalid", auth)).status, 400)
                self.assertEqual((await upload(question, jpeg, auth)).status, 200)
                self.assertEqual((await upload(question, jpeg, auth)).status, 409)
                return {"content": [{"type": "text", "text": "ok"}]}

            self.replies = [sse({"role": "assistant"}, call("turn_head", {"yaw": 60, "pitch": 30}),
                                call("take_photo", {}, index=1), finish="tool_calls"),
                            sse({"content": "A tiny test photo."})]
            await self.say(device, "Look left. What am I holding?")
            await self.reply(device, robot)
            # The photo waits its turn behind the look, and the firmware holds it until the head stops.
            self.assertEqual([rpc["name"] for rpc in self.rpcs], [HEAD, CAMERA])
            messages = self.requests[1]["messages"]
            self.assertEqual(messages[-2]["role"], "tool")
            self.assertEqual(messages[-1]["content"][1]["image_url"]["url"],
                             "data:image/jpeg;base64," + base64.b64encode(jpeg).decode())
            await device.close()
            stored = self.memory.read_bytes() + Path(f"{self.memory}-wal").read_bytes() \
                if Path(f"{self.memory}-wal").exists() else self.memory.read_bytes()
            self.assertNotIn(b"local-photo", stored)
            self.assertNotIn(base64.b64encode(jpeg), stored)

    async def test_goodbye_ends_the_session(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([HEAD])
            self.replies = [sse({"role": "assistant"}, call("sleep", {}), finish="tool_calls"),
                            sse({"content": "Good night!"})]
            with mock.patch("stackchan.device.GOODBYE", 0.2):
                await self.say(device, "Go to sleep.")
                await self.reply(device)
                center = (await device.receive_json())["payload"]
                self.assertEqual((center["method"], center["params"]),
                                 ("tools/call", {"name": HEAD, "arguments": {"yaw": 0, "pitch": 0}}))
                await device.send_json({"type": "mcp", "payload": {"id": center["id"], "result": {
                    "content": [{"type": "text", "text": "true"}]}}})
                # Only a closed session lets the robot go idle and, later, sleep.
                self.assertEqual((await device.receive()).type, WSMsgType.CLOSE)
            self.assertEqual(self.speech.spoken, [("Good night!", "english")])
            self.assertEqual(json.loads(self.requests[1]["messages"][-1]["content"])["message"],
                             "You are entering sleep mode.")

    async def test_lookup_face(self):
        async with asyncio.timeout(10):
            async def search(query):
                await asyncio.sleep(0.3)  # long enough for the words said before it to start playing
                return {"answer": "Rain.", "sources": [{"title": "Example", "url": "https://example.org"}]}

            self.enterContext(mock.patch.object(self.backend, "current_search", return_value=search))
            device, _ = await self.connect([])
            lookup = call("search_web", {"query": "Shanghai weather today"})
            self.replies = [sse({"role": "assistant", "content": "Let me look that up."}, lookup, finish="tool_calls"),
                            sse({"content": "Rain today, says Example."})]
            await self.say(device, "Will it rain?")
            events, _ = await self.reply(device)
            # The face turns doubtful during the lookup, then clears as the answer plays.
            self.assertEqual(events[2:], [("llm", "doubtful"), ("llm", "neutral"), ("tts", "stop")])
            self.assertEqual(self.speech.spoken[-1], ("Rain today, says Example.", "english"))

            # A face the model picks after the lookup stays up.
            self.replies = [sse({"role": "assistant"}, lookup, finish="tool_calls"),
                            sse({"role": "assistant"}, call("express", {"emotion": "sad"}), finish="tool_calls"),
                            sse({"content": "Rain all week."})]
            await self.say(device, "And tomorrow?")
            events, _ = await self.reply(device)
            self.assertEqual(events[2:], [("llm", "doubtful"), ("llm", "sad"), ("tts", "stop")])

            # So does one picked alongside the lookup, though the lookup finishes after it.
            self.replies = [sse({"role": "assistant"}, lookup, call("express", {"emotion": "happy"}, index=1),
                                finish="tool_calls"),
                            sse({"content": "Sunny on Sunday."})]
            await self.say(device, "And the weekend?")
            events, _ = await self.reply(device)
            self.assertEqual(events[2:], [("llm", "doubtful"), ("llm", "happy"), ("tts", "stop")])
            await device.close()

    async def test_prompt_edits_apply_from_the_next_conversation(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([])
            self.replies = [sse({"content": "Hi."})]
            await self.say(device, "Hello.")
            await self.reply(device)
            await device.close()
            # Edited by hand, as on the admin page: the next connection reads the new text.
            self.prompts.file("personality").write_text("You are a pirate robot.\n", encoding="utf-8")
            old_tool_prompt = self.prompts.folder / "tools" / "express.md"
            old_tool_prompt.parent.mkdir(exist_ok=True)
            old_tool_prompt.write_text("Make a face.\n", encoding="utf-8")
            device, _ = await self.connect([])
            self.replies = [sse({"content": "Arr."})]
            await self.say(device, "Hello again.")
            await self.reply(device)
            first, second = self.requests
            self.assertEqual(first["messages"][0]["content"], "Test prompt")
            self.assertEqual(second["messages"][0]["content"], "You are a pirate robot.")
            self.assertEqual(second["tools"], first["tools"])
            await device.close()

    async def test_quiet_session_ends(self):
        async with asyncio.timeout(10):
            with mock.patch("stackchan.device.IDLE", 0.3):
                device, _ = await self.connect([])
                self.assertEqual((await device.receive()).type, WSMsgType.CLOSE)

    async def test_home_rows(self):
        rows = {row["label"]: row for row in await self.backend.describe()}
        self.assertNotIn("Mode", rows)
        model = rows["Language model"]
        self.assertEqual((model["value"], model["note"], model["problem"]), ("test-model", self.base_url, False))
        self.assertEqual((rows["Web search"]["value"], rows["Web search"]["problem"]), ("DuckDuckGo", False))
        with mock.patch.object(settings.tools, "search_provider", "tavily"):
            with self.assertLogs(level="WARNING"):
                fallback_row = {r["label"]: r for r in await self.backend.describe()}["Web search"]
            self.assertEqual((fallback_row["value"], fallback_row["problem"]), ("DuckDuckGo", True))
            self.assertIn("TAVILY_API_KEY", fallback_row["note"])
            with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "tvly-test"}):  # a bridge started with the key
                started = Local(self.speech, self.prompts, self.memory, self.people)
                on_row = {r["label"]: r for r in await started.describe()}
                self.assertEqual((on_row["Web search"]["value"], on_row["Web search"]["problem"]), ("Tavily", False))
        self.speech.ready["asr"] = 1.04
        self.assertEqual((await self.backend.describe())[1]["note"], "Loaded in 1.0s")
        self.assertNotIn("Lip-sync", [r["label"] for r in await self.backend.describe()])  # only Fish loads it
        self.speech.ready["lipsync"] = 0.44
        lip_sync = [r for r in await self.backend.describe() if r["label"] == "Lip-sync"]
        self.assertEqual([(r["value"], r["note"], r["problem"]) for r in lip_sync],
                         [("en_w2v2_tiny_fc_10ms", "Loaded in 0.4s", False)])
        asked = self.model_lists
        self.assertEqual((await self.backend.describe())[0], model)
        with self.saved(local_model="missing"):
            model = (await self.backend.describe())[0]
        self.assertEqual(self.model_lists, asked)  # changing the selection reuses the server's list
        self.assertEqual((model["note"], model["problem"]), (f"{self.base_url} doesn't list it", True))
        with self.saved(base_url="http://127.0.0.1:9/v1"):
            model = (await self.backend.describe())[0]
        self.assertIn("http://127.0.0.1:9/v1", model["note"])
        self.assertTrue(model["problem"])

    async def test_openai_session_streams_with_the_same_agent_tools(self):
        async def responses(request):
            self.assertEqual(request.headers["Authorization"], "Bearer cloud-key")
            self.requests.append(await request.json())
            event = {"type": "response.output_text.delta", "output_index": 0, "content_index": 0,
                     "item_id": "msg_1", "delta": "Hello!"}
            return web.Response(text=f"data: {json.dumps(event)}\n\n", content_type="text/event-stream")

        server = web.Application()
        server.router.add_post("/v1/responses", responses)
        upstream = TestServer(server)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)
        self.enterContext(mock.patch.dict(llm.CLOUD, openai=llm.CLOUD["openai"]._replace(url=str(upstream.make_url("/v1")))))
        self.enterContext(mock.patch.dict(os.environ, {"OPENAI_API_KEY": "cloud-key", "LLM_API_KEY": "local-key"}))
        for model, effort in [("gpt-5-mini", "default"), ("gpt-6-luna", "none"), ("gpt-4.1-mini", "low")]:
            with self.saved(provider="openai", openai_model=model, openai_reasoning=effort):
                async with asyncio.timeout(10):
                    device, _ = await self.connect([])
                    await self.say(device, "Hi.")
                    await self.reply(device)
                    await device.close()
            self.assertEqual(self.requests[-1]["model"], model)
        default, request, unsupported = self.requests
        self.assertNotIn("reasoning", default)
        self.assertEqual(request["reasoning"], {"effort": "none"})
        self.assertNotIn("reasoning", unsupported)
        self.assertFalse(request["store"])
        self.assertIn("speak", [tool["name"] for tool in request["tools"]])
        self.assertEqual(self.speech.spoken, [("Hello!", "english")] * 3)

    async def test_claude_and_gemini_stream_speak_tool_calls(self):
        async def claude(request):
            self.assertEqual(request.headers["Authorization"], "Bearer claude-key")
            body = await request.json()
            self.assertEqual(body["model"], "claude-sonnet-4-6")
            self.requests.append(body)
            self.assertIn("speak", [tool["name"] for tool in body["tools"]])
            events = [
                {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant",
                 "model": body["model"], "content": [], "usage": {"input_tokens": 10, "output_tokens": 1}}},
                {"type": "content_block_start", "index": 0,
                 "content_block": {"type": "tool_use", "id": "toolu_1", "name": "speak", "input": {}}},
                {"type": "content_block_delta", "index": 0,
                 "delta": {"type": "input_json_delta", "partial_json": '{"text":"Hello from Claude!"}'}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 8}},
                {"type": "message_stop"},
            ]
            text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
            return web.Response(text=text, content_type="text/event-stream")

        async def gemini(request):
            self.assertEqual(request.headers["x-goog-api-key"], "gemini-key")
            body = await request.json()
            self.requests.append(body)
            self.assertIn("speak", [f["name"] for tool in body["tools"] for f in tool["functionDeclarations"]])
            self.assertIn("Hello from Claude!", json.dumps(body["contents"]))
            part = {"functionCall": {"name": "speak", "args": {"text": "Hello from Gemini!"}}}
            event = {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}]}
            return web.Response(text=f"data: {json.dumps(event)}\n\n", content_type="text/event-stream")

        server = web.Application()
        server.router.add_post("/v1/messages", claude)
        server.router.add_post("/v1beta/models/gemini-2.5-flash-lite:streamGenerateContent", gemini)
        server.router.add_post("/v1beta/models/gemini-2.5-flash:streamGenerateContent", gemini)
        server.router.add_post("/v1beta/models/gemini-3-flash-preview:streamGenerateContent", gemini)
        upstream = TestServer(server)
        await upstream.start_server()
        self.addAsyncCleanup(upstream.close)

        async def check_reply(provider, model, key, effort="low"):
            cloud = llm.CLOUD[provider]._replace(url=str(upstream.make_url("")).rstrip("/"))
            os.environ[cloud.key_env] = key
            self.speech.spoken.clear()
            options = {f"{provider}_model": model, f"{provider}_reasoning": effort}
            with mock.patch.dict(llm.CLOUD, {provider: cloud}), self.saved(provider=provider, **options):
                async with asyncio.timeout(15):
                    device, _ = await self.connect([])
                    await self.say(device, "Hi.")
                    await self.reply(device)
                    await device.close()
                self.assertEqual(self.speech.spoken, [(f"Hello from {cloud.label}!", "english")])

        await check_reply("anthropic", "claude-sonnet-4-6", "claude-key")
        await check_reply("gemini", "models/gemini-2.5-flash-lite", "gemini-key", "none")
        await check_reply("gemini", "gemini-2.5-flash", "gemini-key")
        # The robot uses the same Gemini API as the picker even on a Mac configured for Vertex AI.
        with mock.patch.dict(os.environ, GOOGLE_GENAI_USE_VERTEXAI="true", GOOGLE_GENAI_API_VERSION="v1"):
            await check_reply("gemini", "gemini-3-flash-preview", "gemini-key")
        claude_request, lite, flash, preview = self.requests
        self.assertEqual(claude_request["output_config"]["effort"], "low")
        self.assertEqual(claude_request["thinking"], {"type": "adaptive", "display": "omitted"})
        self.assertEqual(lite["generationConfig"]["thinkingConfig"], {"thinking_budget": 0})
        self.assertEqual(flash["generationConfig"]["thinkingConfig"], {"thinking_level": "LOW"})
        self.assertEqual(preview["generationConfig"]["thinkingConfig"], {"thinking_level": "LOW"})

    async def test_saved_model_applies_from_the_next_conversation(self):
        async with asyncio.timeout(10):
            for model, reasoning in (("test-model", "low"), ("other-model", "none"), ("local-codex", "not supported")):
                with self.saved(local_model=model, reasoning=reasoning):
                    device, _ = await self.connect([])
                    self.replies = [sse({"content": "Hi."})]
                    await self.say(device, "Hello?")
                    await self.reply(device)
                    await device.close()
                request = self.requests[-1]
                self.assertEqual(request["model"], model)
                if reasoning == "not supported":
                    self.assertNotIn("reasoning_effort", request)
                else:
                    self.assertEqual(request["reasoning_effort"], reasoning)

    async def test_model_error_is_one_warning(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([])
            self.replies = [400]
            with self.assertLogs(level="WARNING") as logs:
                await self.say(device, "Hello?")
                with self.assertRaises(TimeoutError):
                    await device.receive(timeout=0.4)
            self.assertEqual([line for line in logs.output if "Language model" in line or "Local reply" in line],
                             ["WARNING:root:Language model request failed: Error code: 400 - No models loaded"])
            await device.close()

    async def test_abort_stops_reply(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([])
            self.replies = [sse(*({"content": f"Sentence {n}. "} for n in range(12)))]
            await self.say(device, "Tell me a long story.")
            self.assertEqual((await device.receive_json())["type"], "stt")
            self.assertEqual((await device.receive_json())["state"], "start")
            await device.receive_bytes()
            await device.send_json({"type": "abort"})
            _, frames = await self.reply(device)
            self.assertLess(frames, 23)
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(device.receive(), 0.4)
            await device.close()

    async def test_speech_bubble_shows_each_sentence_before_its_audio(self):
        settings.speech.show_speech_bubble = True
        async with asyncio.timeout(10):
            device, _ = await self.connect([])
            self.replies = [sse({"content": "Hello! Goodbye."})]
            await self.say(device, "Say hello and goodbye.")
            self.assertEqual((await device.receive_json())["type"], "stt")
            self.assertEqual((await device.receive_json())["state"], "start")
            for sentence in ("Hello!", "Goodbye."):
                caption = await device.receive_json()
                self.assertEqual((caption["type"], caption["state"], caption["text"]), ("tts", "sentence_start", sentence))
                for _ in range(2):
                    self.assertTrue(await device.receive_bytes())
            self.assertEqual((await device.receive_json())["state"], "stop")
            await device.close()

    async def test_lip_sync_cues_travel_in_each_audio_frame(self):
        self.speech.cues = [(visemes.CLOSED, 960), (visemes.EE, 960), (visemes.OO, 960), (visemes.REST, SAMPLES)]
        speaker = opus.Decoder(RATE, 1)

        async def first_frame(device):
            self.replies = [sse({"content": "Peekaboo!"})]
            await self.say(device, "Say peekaboo.")
            while (message := await device.receive()).type != WSMsgType.BINARY:
                pass
            kind, _, size = struct.unpack("!BBH", message.data[:4])
            self.assertEqual((kind, size), (0, len(message.data) - 4))
            await self.reply(device)
            await device.close()
            return message.data[4:]

        async with asyncio.timeout(10):
            device, _ = await self.connect([], saga_viseme_v1=True)
            self.assertEqual(self.hello["features"], {"saga_viseme_v1": True})
            payload = await first_frame(device)
            self.assertEqual(payload[:2], bytes.fromhex("0135"))  # closed, EE, OO: 40 ms each
            self.assertEqual(len(speaker.decode(payload[2:], SAMPLES)), FRAME_BYTES)
            # A robot that did not ask, or asked with anything but true, gets the plain Opus it always did.
            for asked in ({}, {"saga_viseme_v1": 1}):
                device, _ = await self.connect([], "robot-2", **asked)
                self.assertNotIn("features", self.hello)
                self.assertEqual(len(speaker.decode(await first_frame(device), SAMPLES)), FRAME_BYTES)

    async def test_replies_are_logged(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([HEAD])
            self.replies = [
                sse({"role": "assistant", "content": "Hi there!"}, call("express", {"emotion": "happy"}),
                    finish="tool_calls"),
                sse({"content": "I smiled "}, {"content": "at you."}),
            ]
            with self.assertLogs(level="INFO") as logs:
                await self.say(device, "Hello!")
                await self.reply(device)
            await device.close()
            heard = next(i for i, line in enumerate(logs.output) if line.endswith(": Hello!"))
            self.assertIn("INFO:root:Replied: Hi there! I smiled at you.", logs.output[heard:])

    async def test_each_tool_call_is_logged_with_its_result(self):
        async def reject(payload):
            return {"isError": True, "content": [{"type": "text", "text": "Move rejected"}]}

        async with asyncio.timeout(10):
            device, _ = await self.connect([HEAD])
            self.replies = [
                sse({"role": "assistant"}, call("express", {"emotion": "happy"}),
                    call("turn_head", {"yaw": 30, "pitch": 40}, index=1), finish="tool_calls"),
                sse({"role": "assistant"}, call("speak", {"text": "I could not."}), finish="tool_calls"),
            ]
            with self.assertLogs(level="INFO") as logs:
                await self.say(device, "Hello!")
                await self.reply(device, on_rpc=reject)
            await device.close()
        self.assertEqual([(r.levelname, r.getMessage()) for r in logs.records if r.getMessage().startswith("Tool:")], [
            ("INFO", "Tool: express(emotion=happy) — Your expression is now happy."),
            ("WARNING", "Tool: turn_head(yaw=30, pitch=40) — Move rejected"),
        ])  # speak has no line of its own: its words are logged as the reply, like what was heard
        self.assertIn("INFO:root:Replied: I could not.", logs.output)

    async def test_wake_word_is_greeted_back(self):
        async with asyncio.timeout(10):
            device, _ = await self.connect([])
            self.replies = [sse({"content": "Hey, what's up?"})]
            # The firmware reports the wake word, then opens the mic as it would after a tap.
            await device.send_json({"type": "listen", "state": "detect", "text": "Hi,Stack Chan"})
            await device.send_json({"type": "listen", "state": "start", "mode": "auto"})
            events, frames = await self.reply(device)
            self.assertEqual(events, [("stt", "Hi, Stack Chan"), ("tts", "start"), ("tts", "stop")])
            self.assertEqual(frames, 2)
            self.assertEqual(self.speech.heard, [])  # the robot recognized the words, so ASR has nothing to do
            self.assertEqual(self.speech.spoken, [("Hey, what's up?", "english")])
            last = self.requests[0]["messages"][-1]
            self.assertEqual((last["role"], unstamped(last["content"])), ("user", "Heard: Hi, Stack Chan"))
            await device.close()


class ToolRowTest(unittest.TestCase):
    def result(self, content, name="turn_head", status="success"):
        return ToolMessage(content, name=name, tool_call_id="1", status=status)

    def test_row_follows_the_result(self):
        call = {"id": "1", "name": "search_web", "args": {"query": "weather"}}
        cases = [
            (call, self.result('{"message": "You searched the web."}', "search_web"),
             ("search_web(query=weather)", "You searched the web.", False)),
            (call, self.result('{"error": "No answer"}', "search_web"), ("search_web(query=weather)", "No answer", True)),
            (call, self.result("Error invoking tool 'search_web' with kwargs {'query': 'weather'} with error:\n"
                               " query: bad  input\n Please fix the error and try again.", "search_web", "error"),
             ("search_web(query=weather)", "query: bad input", True)),
            (call, self.result("Error: search_web is not a valid tool", "search_web", "error"),
             ("search_web(query=weather)", "Error: search_web is not a valid tool", True)),
            (call, self.result("not json", "search_web"), ("search_web(query=weather)", None, False)),
            (call, self.result("5", "search_web"), ("search_web(query=weather)", None, False)),
            (None, self.result('{"success": true}', "sleep"), ("sleep()", None, False)),  # a call that is no longer known
            ({"id": "1", "name": "sleep", "args": '{"oops'}, self.result("Bad call", "sleep", "error"),
             ('sleep({"oops)', "Bad call", True)),  # arguments the model left malformed
        ]
        for request, result, expected in cases:
            with self.subTest(result=result.content):
                item = agent.tool_row(request, result)
                self.assertEqual((item["label"], item["value"], item["note"], item["problem"]), ("Tool", *expected))

    def test_long_drawings_and_errors_stay_on_one_line(self):
        code = "local dot = lv.circle(160,120,8)\n" * 20
        item = agent.tool_row({"id": "1", "name": "show", "args": {"code": code, "duration": 5}},
                              self.result('{"error": "' + "x" * 500 + '"}', "show"))
        self.assertRegex(item["value"], r"^show\(code=local dot = lv\.circle\(160,120,8\) local dot = .*…, duration=5\)$")
        self.assertEqual(len(item["note"]), agent.NOTE_WIDTH)
        self.assertTrue(item["note"].endswith("…") and "\n" not in item["value"])


class TavilyTest(unittest.IsolatedAsyncioTestCase):
    async def test_search_is_trimmed_and_fails_softly(self):
        from langchain_tavily import TavilySearch
        with mock.patch.dict(os.environ, {"TAVILY_API_KEY": "tvly-test"}):
            found = {"answer": "Rain.", "results": [{"title": f"T{n}", "url": f"https://e.org/{n}",
                                                     "content": "x" * 900, "score": 0.9} for n in range(5)]}
            with mock.patch.object(TavilySearch, "ainvoke", mock.AsyncMock(return_value=found)) as invoke:
                result = await local_search.tavily_search()("weather in Shanghai today")
            invoke.assert_awaited_once_with({"query": "weather in Shanghai today"})
            self.assertEqual(result, {"answer": "Rain.",
                                      "note": "Answer in one or two short spoken sentences with the key facts.",
                                      "sources": [{"title": f"T{n}", "url": f"https://e.org/{n}"} for n in range(3)]})
            with mock.patch.object(TavilySearch, "ainvoke", mock.AsyncMock(return_value={**found, "answer": None})):
                result = await local_search.tavily_search()("weather in Shanghai today")
            self.assertEqual([len(s["content"]) for s in result["sources"]], [300, 300, 300])
            with mock.patch.object(TavilySearch, "ainvoke", mock.AsyncMock(side_effect=RuntimeError("quota"))):
                self.assertIn("error", await local_search.tavily_search()("anything"))
        with mock.patch.dict(os.environ, clear=True):
            self.assertIsNone(local_search.tavily_search())


class DuckDuckGoTest(unittest.IsolatedAsyncioTestCase):
    async def test_search_is_trimmed_and_fails_softly(self):
        from langchain_community.utilities import DuckDuckGoSearchAPIWrapper

        found = [{"title": f"T{n}", "link": f"https://e.org/{n}", "snippet": "x" * 900} for n in range(5)]
        with mock.patch.object(DuckDuckGoSearchAPIWrapper, "results", return_value=found) as invoke:
            search, provider = local_search.make_search("duckduckgo")
            self.assertEqual(provider, "duckduckgo")
            result = await search("weather in Shanghai today")
        invoke.assert_called_once_with("weather in Shanghai today", 3, source="text")
        self.assertEqual(result, {"sources": [{"title": f"T{n}", "url": f"https://e.org/{n}",
                                               "content": "x" * 300} for n in range(3)],
                                  "note": "Answer in one or two short spoken sentences with the key facts."})
        for empty in ([], [{"Result": "No good DuckDuckGo Search Result was found"}]):
            with mock.patch.object(DuckDuckGoSearchAPIWrapper, "results", return_value=empty):
                self.assertEqual(await local_search.duckduckgo_search()("nothing"),
                                 {"error": "No results were found for this lookup."})
        with mock.patch.object(DuckDuckGoSearchAPIWrapper, "results", side_effect=RuntimeError("blocked")):
            self.assertIn("error", await local_search.duckduckgo_search()("anything"))
        with mock.patch.dict(os.environ, clear=True), self.assertLogs(level="WARNING"):
            fallback, provider = local_search.make_search("tavily")
            self.assertEqual(provider, "duckduckgo")
            self.assertTrue(callable(fallback))
        with mock.patch.dict(os.environ, clear=True):
            with mock.patch("stackchan.local.search.urllib.request.getproxies",
                            return_value={"https": "http://127.0.0.1:1082"}):
                local_search.duckduckgo_search()
                self.assertEqual(os.environ.get("DDGS_PROXY"), "http://127.0.0.1:1082")
        with mock.patch.dict(os.environ, {"DDGS_PROXY": "http://127.0.0.1:9999"}, clear=True):
            with mock.patch("stackchan.local.search.urllib.request.getproxies",
                            return_value={"https": "http://127.0.0.1:1082"}):
                local_search.duckduckgo_search()
                self.assertEqual(os.environ.get("DDGS_PROXY"), "http://127.0.0.1:9999")
        with self.assertRaises(ValueError):
            local_search.make_search("other")


class PartsTest(unittest.TestCase):
    def test_sentences(self):
        self.assertEqual(split("It costs 3.5 dollars. Want one?\n- **Yes**, please.\n你好！🤖今天"),
                         ["It costs 3.5 dollars.", "Want one?", "Yes, please.", "你好！", "今天"])
        self.assertEqual(split("[hello there.] "), ["hello there."])
        self.assertEqual(split(""), [])

    def test_degrees_are_spoken(self):
        self.assertEqual(split("It is 18.8°C (65°F) today. Turn 90° left. "),
                         ["It is 18.8 degrees Celsius (65 degrees Fahrenheit) today.", "Turn 90 degrees left."])
        self.assertEqual(split("上海今天18°C。"), ["上海今天18摄氏度。"])

    def test_kokoro_voice(self):
        self.enterContext(mock.patch.multiple(settings.speech.voices, english="af_bella", mandarin="zf_xiaobei",
                                              spanish="ef_dora"))
        self.assertEqual(kokoro_voice("Hello", "english"), "af_bella")
        self.assertEqual(kokoro_voice("你好", "english"), "zf_xiaobei")
        self.assertEqual(kokoro_voice("OK", "chinese"), "af_bella")
        self.assertEqual(kokoro_voice("Hola", "spanish"), "ef_dora")
        self.assertEqual(kokoro_voice("Hallo", "german"), "af_bella")
        voices = settings.speech.voices.model_copy(update={"english": "af_heart"})
        with mock.patch.object(settings, "speech", settings.speech.model_copy(update={"voices": voices})):
            self.assertEqual(kokoro_voice("Hello", "english"), "af_heart")  # a saved voice speaks the next sentence

    def test_endpointer(self):
        vad = Endpointer()
        self.assertIsNone(vad.feed(bytes(VAD_FRAME * 100)))  # silence never opens a turn
        self.assertIsNone(vad.flush())
        vad.reset(manual=True)
        self.assertIsNone(vad.feed(bytes(VAD_FRAME * 3 + 10)))
        self.assertEqual(len(vad.flush()), VAD_FRAME * 3)
