import asyncio
import base64
import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

import httpx
from aiohttp import WSMessage, WSMsgType
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from stackchan.audio import FRAME_BYTES
from stackchan.device import Device
from stackchan.local.backend import Conversation as LocalConversation
from stackchan.local.vad import FRAME_BYTES as VAD_FRAME
from stackchan.realtime import Conversation as RealtimeConversation
from stackchan.tools import NATIVE_GESTURES, Toolbox
from support import make_prompts
from test_local import FakeSpeech, call, sse, unstamped


class LocalTurnTest(unittest.IsolatedAsyncioTestCase):
    async def run_turns(self, transcripts, replies, *, search=None):
        requests = []

        def completion(request):
            requests.append(json.loads(request.content))
            chunks = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in replies.pop(0))
            return httpx.Response(200, text=chunks + "data: [DONE]\n\n",
                                  headers={"Content-Type": "text/event-stream"})

        wire = mock.MagicMock(closed=False, send_json=mock.AsyncMock(), send_bytes=mock.AsyncMock())
        device = Device(wire, {"version": 3}, "http://bridge/vision")
        device.tools.add(NATIVE_GESTURES["nod"])
        device.call_tool = mock.AsyncMock(return_value={"state": "done"})
        speech = FakeSpeech()
        speech.transcripts = list(transcripts)
        async with (asyncio.timeout(5), AsyncSqliteSaver.from_conn_string(":memory:") as memory,
                    httpx.AsyncClient(transport=httpx.MockTransport(completion)) as client):
            chat = ChatOpenAI(model="test-model", api_key="test-key", http_async_client=client)
            backend = SimpleNamespace(prompts=make_prompts(self), memory=memory, speech=speech, current_search=lambda: search)
            conversation = LocalConversation(backend, device, "test-robot", chat)
            for _ in transcripts:
                await conversation.answer(bytes(VAD_FRAME), asyncio.get_running_loop().time())
            history = (await conversation.agent().aget_state(conversation.config)).values["messages"]
        events = [(event.args[0]["type"], event.args[0].get("state") or event.args[0].get("text"))
                  for event in wire.send_json.await_args_list]
        return requests, history, events, wire.send_bytes.await_count, speech.spoken, device.call_tool

    async def test_overheard_speech_stays_silent_then_stackchan_answers(self):
        transcripts = ["Alex, pass me the remote", "StackChan, ask me which city", "Shanghai"]
        replies = [
            sse({"content": "I heard you."}, call("stay_quiet", {}), finish="tool_calls"),
            sse({"content": ""}),
            sse(call("speak", {"text": "Which city?"}), call("express", {"gesture": "nod"}, index=1),
                finish="tool_calls"),
            sse({"content": ""}),
            sse({"content": "Shanghai, got it."}),
        ]
        requests, history, events, frames, spoken, head = await self.run_turns(transcripts, replies)

        self.assertEqual(len(requests), 5)
        self.assertEqual(replies, [])
        self.assertEqual([tool["function"]["name"] for tool in requests[0]["tools"]][-2:], ["speak", "stay_quiet"])
        self.assertEqual(requests[1]["messages"][-1]["tool_call_id"], "call-stay_quiet")
        self.assertIn("Which city?", json.dumps(requests[-1]["messages"]))
        self.assertEqual([unstamped(message.text) for message in history if message.type == "human"], transcripts)
        self.assertEqual(spoken, [("Which city?", "english"), ("Shanghai, got it.", "english")])
        self.assertEqual(frames, 4)
        self.assertEqual(events, [
            ("stt", transcripts[1]), ("tts", "start"), ("tts", "stop"),
            ("stt", transcripts[2]), ("tts", "start"), ("tts", "stop"),
        ])
        head.assert_awaited_once()
        self.assertEqual(head.await_args.args, (NATIVE_GESTURES["nod"],))

    async def test_silent_nod_stays_silent_after_the_tools_return(self):
        replies = [sse({"content": "Sure."}, call("stay_quiet", {}),
                       call("express", {"gesture": "nod"}, index=1), finish="tool_calls"),
                   sse({"content": "I nodded."})]
        requests, _, events, frames, spoken, head = await self.run_turns(["Please nod silently."], replies)
        self.assertEqual(len(requests), 2)
        properties = {tool["function"]["name"]: tool["function"]["parameters"].get("properties", {})
                      for tool in requests[0]["tools"]}
        self.assertEqual(properties["stay_quiet"], {})
        self.assertEqual(set(properties["speak"]), {"text"})
        self.assertIn("gesture", properties["express"])
        self.assertEqual((events, frames, spoken), ([], 0, []))
        head.assert_awaited_once()
        self.assertEqual(head.await_args.args, (NATIVE_GESTURES["nod"],))

    async def test_invalid_speak_sends_no_audio(self):
        bad_call = call("speak", {"text": "", "extra": True})
        requests, _, events, frames, spoken, head = await self.run_turns(
            ["Say hello."], [sse(bad_call, finish="tool_calls"), sse({"content": ""})],
        )
        self.assertEqual(len(requests), 2)
        self.assertEqual((events, frames, spoken), ([], 0, []))
        head.assert_not_awaited()

    async def test_stay_quiet_wins_when_both_voice_tools_are_called(self):
        replies = [sse(call("speak", {"text": "Sure."}), call("express", {"gesture": "nod"}, index=1),
                       call("stay_quiet", {}, index=2), finish="tool_calls"),
                   sse(call("speak", {"text": "I nodded."}, call_id="call-speak-again"), finish="tool_calls"),
                   sse({"content": ""})]
        requests, _, events, frames, spoken, head = await self.run_turns(["Nod."], replies)
        self.assertEqual(len(requests), 3)
        self.assertEqual((events, frames, spoken), ([], 0, []))
        head.assert_awaited_once()
        self.assertEqual(head.await_args.args, (NATIVE_GESTURES["nod"],))

    async def test_speak_does_not_end_a_turn_with_a_search(self):
        replies = [sse(call("speak", {"text": "Let me check."}),
                       call("search_web", {"query": "Shanghai weather"}, index=1), finish="tool_calls"),
                   sse({"content": "Rain in Shanghai."})]
        search = mock.AsyncMock(return_value={"answer": "Rain.", "sources": []})
        requests, _, _, _, spoken, _ = await self.run_turns(["Will it rain?"], replies, search=search)

        search.assert_awaited_once_with("Shanghai weather")
        self.assertEqual(len(requests), 2)
        results = {message["tool_call_id"]: message["content"]
                   for message in requests[1]["messages"] if message["role"] == "tool"}
        self.assertIn("Rain.", results["call-search_web"])
        self.assertEqual(spoken, [("Let me check.", "english"), ("Rain in Shanghai.", "english")])


class RealtimeTurnTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = mock.MagicMock(send_json=mock.AsyncMock())
        self.wire = mock.MagicMock(closed=False, send_json=mock.AsyncMock(), send_bytes=mock.AsyncMock())
        self.device = Device(self.wire, {"version": 3}, "http://bridge/vision")
        self.toolbox = Toolbox(self.device, make_prompts(self))
        self.toolbox.call = mock.AsyncMock(wraps=self.toolbox.call)
        self.conversation = RealtimeConversation(self.device, self.api, self.toolbox, "marin")

    async def send(self, kind, **fields):
        event = json.dumps({"type": kind, **fields})
        self.api.__aiter__.return_value = [WSMessage(WSMsgType.TEXT, event, None)]
        await self.conversation.read_api()

    async def start_response(self, item, response_id):
        await self.send("input_audio_buffer.committed", item_id=item)
        request = self.api.send_json.await_args.args[0]
        self.assertEqual(request["type"], "response.create")
        self.assertEqual(request["response"]["input"][-1], {"type": "item_reference", "id": item})
        self.assertNotIn("output_modalities", request["response"])  # use the session's native audio
        await self.send("response.created", response={"id": response_id})

    async def finish_response(self, response_id, *output, status="completed"):
        await self.send("response.done", response={"id": response_id, "status": status, "output": list(output)})

    async def audio(self, response_id, item_id):
        await self.send("response.output_audio.delta", response_id=response_id, item_id=item_id,
                        delta=base64.b64encode(bytes(FRAME_BYTES)).decode())

    async def test_overheard_speech_stays_silent_then_stackchan_answers(self):
        await self.start_response("overheard", "ignored")
        await self.audio("ignored", "ignored-audio")
        self.assertTrue(self.conversation.audio.empty())
        await self.finish_response("ignored",
                                   {"id": "ignored-audio", "type": "message", "role": "assistant"},
                                   {"id": "quiet", "type": "function_call", "name": "stay_quiet", "arguments": "{}"})
        for item in ("ignored-audio", "quiet", "overheard"):
            self.api.send_json.assert_any_await({"type": "conversation.item.delete", "item_id": item})
        self.assertEqual(self.api.send_json.await_count, 4)
        self.wire.send_json.assert_not_awaited()
        self.wire.send_bytes.assert_not_awaited()
        self.toolbox.call.assert_not_awaited()

        await self.start_response("directed", "answer")
        self.assertEqual(self.api.send_json.await_args.args[0]["response"]["input"],
                         [{"type": "item_reference", "id": "directed"}])
        await self.audio("answer", "reply")
        await self.finish_response("answer", {"id": "reply", "type": "message", "role": "assistant"})

        stopped = asyncio.Event()

        async def send(event):
            if event["state"] == "stop":
                stopped.set()

        self.wire.send_json.side_effect = send
        player = asyncio.create_task(self.conversation.play())
        try:
            await asyncio.wait_for(stopped.wait(), 2)
        finally:
            player.cancel()
            await asyncio.gather(player, return_exceptions=True)
        self.wire.send_bytes.assert_awaited_once()
        self.assertEqual([event.args[0]["state"] for event in self.wire.send_json.await_args_list], ["start", "stop"])
        await self.send("input_audio_buffer.committed", item_id="follow-up")
        followup = self.api.send_json.await_args.args[0]["response"]
        self.assertEqual([item["id"] for item in followup["input"]], ["directed", "reply", "follow-up"])

    async def test_incomplete_response_cannot_release_audio_or_tools(self):
        await self.start_response("input", "incomplete")
        await self.audio("incomplete", "partial-audio")
        await self.finish_response("incomplete",
                                   {"id": "partial-audio", "type": "message", "role": "assistant"},
                                   {"id": "gesture", "type": "function_call", "name": "express",
                                    "arguments": '{"gesture":"nod"}'}, status="incomplete")
        self.assertEqual(self.conversation.audio.get_nowait(), (None, b""))
        self.assertTrue(self.conversation.audio.empty())
        self.assertFalse(self.device.turn_busy())
        self.toolbox.call.assert_not_awaited()

    async def test_pending_audio_is_excluded_from_a_tool_followup(self):
        self.toolbox.ctx.search = mock.AsyncMock(return_value={"answer": "Sunny."})
        await self.start_response("directed", "answer")
        self.api.send_json.reset_mock()

        await self.send("input_audio_buffer.committed", item_id="overheard")
        self.api.send_json.assert_not_awaited()
        call = {"type": "function_call", "id": "lookup", "call_id": "call-1",
                "name": "search_web", "arguments": '{"query":"What is the weather?"}'}
        await self.finish_response("answer", call)
        self.toolbox.call.assert_awaited_once_with("search_web", call["arguments"])
        result = self.api.send_json.await_args_list[0].args[0]["item"]
        self.assertEqual((result["type"], result["call_id"]), ("function_call_output", "call-1"))
        followup = self.api.send_json.await_args.args[0]
        self.assertEqual(followup["type"], "response.create")
        self.assertEqual([item["id"] for item in followup["response"]["input"]],
                         ["directed", "lookup", result["id"]])
        await self.send("response.created", response={"id": "follow-up"})
        await self.finish_response("follow-up")
        next_turn = self.api.send_json.await_args.args[0]["response"]
        self.assertEqual(next_turn["input"][-1]["id"], "overheard")

    async def test_expression_only_gets_a_followup_for_native_speech(self):
        await self.start_response("greeting", "face")
        await self.finish_response("face", {"type": "function_call", "id": "face-call", "call_id": "face-result",
                                             "name": "express", "arguments": '{"emotion":"happy"}'})
        result = self.api.send_json.await_args_list[-2].args[0]["item"]
        followup = self.api.send_json.await_args.args[0]
        self.assertEqual(followup["type"], "response.create")
        self.assertEqual([item["id"] for item in followup["response"]["input"]],
                         ["greeting", "face-call", result["id"]])


class RealtimeTurnTimingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = mock.MagicMock(send_json=mock.AsyncMock())
        self.device = Device(None, {"version": 3}, "http://bridge/vision")
        self.device.local_now = mock.Mock(return_value=datetime(2026, 12, 9, 16, tzinfo=timezone.utc))
        self.conversation = RealtimeConversation(self.device, self.api, mock.Mock(**{"instructions.return_value": "Persona."}), "marin")

    def reply_request(self, *items):
        return {"type": "response.create", "response": {
            "instructions": "Persona.\n\nThe current local date and time is 2026-12-09 4:00PM.",
            "input": [{"type": "item_reference", "id": item} for item in items],
        }}

    async def send(self, kind, **fields):
        event = json.dumps({"type": kind, **fields})
        self.api.__aiter__.return_value = [WSMessage(WSMsgType.TEXT, event, None)]
        await self.conversation.read_api()

    async def test_wake_word_is_answered_as_the_first_line(self):
        async def woken():
            yield "wake", "Hi, Stack Chan"

        self.device.events = woken
        self.device.send = mock.AsyncMock()
        await self.conversation.read_device()
        wake_id = self.api.send_json.await_args_list[0].args[0]["item"]["id"]
        self.assertEqual(self.api.send_json.await_args_list, [
            mock.call({"type": "conversation.item.create", "item": {"id": wake_id, "type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "Hi, Stack Chan"}]}}),
            mock.call(self.reply_request(wake_id))])
        self.device.send.assert_not_awaited()
        self.assertTrue(self.device.turn_busy())

    async def test_interrupt_before_response_is_created(self):
        await self.send("input_audio_buffer.committed", item_id="old-input")
        self.api.send_json.assert_awaited_once_with(self.reply_request("old-input"))
        await self.conversation.interrupt()
        await self.send("response.created", response={"id": "old"})
        self.api.send_json.assert_awaited_with({"type": "response.cancel", "response_id": "old"})
        await self.send("response.output_audio.delta", response_id="old", item_id="audio", delta="AAAA")
        await self.send("response.done", response={"id": "old", "status": "cancelled", "output": []})
        self.assertTrue(self.conversation.audio.empty())
        self.assertFalse(self.device.turn_busy())
        self.device.local_now.return_value = self.device.local_now.return_value.replace(minute=1)
        await self.send("input_audio_buffer.committed", item_id="new-input")
        self.assertTrue(self.api.send_json.await_args.args[0]["response"]["instructions"].endswith("4:01PM."))
        await self.send("response.created", response={"id": "next"})
        await self.send("response.output_audio.delta", response_id="next", item_id="new-audio", delta="AAAA")
        self.assertTrue(self.conversation.audio.empty())
        await self.send("response.done", response={"id": "next", "status": "completed", "output": []})
        self.assertEqual(self.conversation.audio.get_nowait(), ("new-audio", bytes(3)))

    async def test_old_response_cannot_release_a_new_turn(self):
        accepted = []
        for committed_first in (True, False):
            item = f"input-{len(accepted)}"
            accepted.append(item)
            self.api.send_json.reset_mock()
            await self.send("response.created", response={"id": "old"})
            await self.send("input_audio_buffer.speech_started")
            if committed_first:
                await self.send("input_audio_buffer.committed", item_id=item)
            old = {"id": "old", "status": "completed", "output": []}
            await self.send("response.done", response=old)
            self.conversation.audio.get_nowait()  # the old reply's stop has reached the player
            self.assertTrue(self.device.turn_busy())
            if not committed_first:
                self.api.send_json.assert_not_awaited()
                await self.send("input_audio_buffer.committed", item_id=item)
            self.api.send_json.assert_awaited_once_with(self.reply_request(*accepted))
            await self.send("response.created", response={"id": "new"})
            await self.send("response.done", response=old)
            self.assertTrue(self.device.turn_busy())
            await self.send("response.done", response={"id": "new", "status": "completed", "output": []})
            self.conversation.audio.get_nowait()
            self.assertFalse(self.device.turn_busy())
