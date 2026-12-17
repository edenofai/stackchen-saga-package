import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from stackchan.device import Device
from stackchan.local.backend import Conversation
from stackchan.local.vad import FRAME_BYTES as VAD_FRAME
from stackchan.tools import NATIVE_GESTURES
from support import FakeSpeech, call, make_people, make_prompts, sse, unstamped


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
        people = make_people(self)
        async with (asyncio.timeout(5), AsyncSqliteSaver.from_conn_string(":memory:") as memory,
                    httpx.AsyncClient(transport=httpx.MockTransport(completion)) as client):
            chat = ChatOpenAI(model="test-model", api_key="test-key", http_async_client=client)
            backend = SimpleNamespace(prompts=make_prompts(self), memory=memory, speech=speech, people=people,
                                      current_search=lambda: search)
            conversation = Conversation(backend, device, "test-robot", chat)
            for _ in transcripts:
                await conversation.answer(bytes(VAD_FRAME), asyncio.get_running_loop().time())
            history = (await conversation.agent().aget_state(conversation.config)).values["messages"]
        events = [(event.args[0]["type"], event.args[0].get("state") or event.args[0].get("text"))
                  for event in wire.send_json.await_args_list]
        return SimpleNamespace(requests=requests, history=history, events=events, frames=wire.send_bytes.await_count,
                               spoken=speech.spoken, robot_calls=device.call_tool)

    async def test_overheard_speech_stays_silent_then_stackchan_answers(self):
        transcripts = ["Alex, pass me the remote", "StackChan, ask me which city", "Shanghai"]
        replies = [
            sse({"content": "I heard you."}, call("stay_quiet", {}), finish="tool_calls"),
            sse(call("speak", {"text": "Which city?"}), call("express", {"gesture": "nod"}, index=1),
                finish="tool_calls"),
            sse({"content": ""}),
            sse({"content": "Shanghai, got it."}),
        ]
        turns = await self.run_turns(transcripts, replies)

        self.assertEqual(len(turns.requests), 4)
        self.assertEqual(replies, [])
        tools = [tool["function"]["name"] for tool in turns.requests[0]["tools"]]
        self.assertEqual(tools[-2:], ["speak", "stay_quiet"])
        self.assertEqual(turns.requests[1]["messages"][-1]["role"], "user")
        self.assertIn("Which city?", json.dumps(turns.requests[-1]["messages"]))
        heard = [unstamped(message.text) for message in turns.history if message.type == "human"]
        self.assertEqual(heard, [f"Heard: {transcript}" for transcript in transcripts])
        self.assertEqual(turns.spoken, [("Which city?", "english"), ("Shanghai, got it.", "english")])
        self.assertEqual(turns.frames, 2 * len(turns.spoken))  # FakeSpeech voices each sentence as two frames
        self.assertEqual(turns.events, [
            ("stt", transcripts[1]), ("tts", "start"), ("tts", "stop"),
            ("stt", transcripts[2]), ("tts", "start"), ("tts", "stop"),
        ])
        turns.robot_calls.assert_awaited_once()
        self.assertEqual(turns.robot_calls.await_args.args, (NATIVE_GESTURES["nod"],))

    async def test_silent_nod_ends_after_the_tools_return(self):
        replies = [sse({"content": "Sure."}, call("stay_quiet", {}),
                       call("express", {"gesture": "nod"}, index=1), finish="tool_calls")]
        turns = await self.run_turns(["Please nod silently."], replies)
        self.assertEqual(len(turns.requests), 1)
        properties = {tool["function"]["name"]: tool["function"]["parameters"].get("properties", {})
                      for tool in turns.requests[0]["tools"]}
        self.assertEqual(properties["stay_quiet"], {})
        self.assertEqual(set(properties["speak"]), {"text"})
        self.assertIn("gesture", properties["express"])
        self.assertEqual((turns.events, turns.frames, turns.spoken), ([], 0, []))
        turns.robot_calls.assert_awaited_once()
        self.assertEqual(turns.robot_calls.await_args.args, (NATIVE_GESTURES["nod"],))

    async def test_stay_quiet_waits_for_a_slow_tool_without_another_model_call(self):
        async def search(query):
            await asyncio.sleep(0.01)
            return {"answer": "Rain.", "sources": []}

        replies = [sse(call("stay_quiet", {}), call("search_web", {"query": "weather"}, index=1),
                       finish="tool_calls")]
        turns = await self.run_turns(["Check silently."], replies, search=search)
        self.assertEqual(len(turns.requests), 1)
        self.assertEqual(turns.spoken, [])
        results = {m.name: m.text for m in turns.history if m.type == "tool"}
        self.assertIn("Rain.", results["search_web"])

    async def test_invalid_speak_sends_no_audio(self):
        bad_call = call("speak", {"text": "", "extra": True})
        turns = await self.run_turns(["Say hello."], [sse(bad_call, finish="tool_calls"), sse({"content": ""})])
        self.assertEqual(len(turns.requests), 2)
        self.assertEqual((turns.events, turns.frames, turns.spoken), ([], 0, []))
        turns.robot_calls.assert_not_awaited()

    async def test_stay_quiet_wins_when_both_voice_tools_are_called(self):
        replies = [sse(call("speak", {"text": "Sure."}), call("express", {"gesture": "nod"}, index=1),
                       call("stay_quiet", {}, index=2), finish="tool_calls")]
        turns = await self.run_turns(["Nod."], replies)
        self.assertEqual(len(turns.requests), 1)
        self.assertEqual((turns.events, turns.frames, turns.spoken), ([], 0, []))
        turns.robot_calls.assert_awaited_once()
        self.assertEqual(turns.robot_calls.await_args.args, (NATIVE_GESTURES["nod"],))

    async def test_repeated_speech_is_suppressed_only_within_the_turn(self):
        words = "Got it — one take only from now on."
        replies = [sse(call("speak", {"text": words}), finish="tool_calls"),
                   sse(call("speak", {"text": words}, call_id="repeat"), finish="tool_calls"),
                   sse({"content": f"\n{words}"}),
                   sse({"content": words})]
        turns = await self.run_turns(["Stop speaking twice.", "Say it again."], replies)
        self.assertEqual(len(turns.requests), 4)
        self.assertEqual(turns.spoken, [(words, "english")] * 2)

    async def test_speak_does_not_end_a_turn_with_a_search(self):
        replies = [sse(call("speak", {"text": "Let me check."}),
                       call("search_web", {"query": "Shanghai weather"}, index=1), finish="tool_calls"),
                   sse({"content": "Rain in Shanghai."})]
        search = mock.AsyncMock(return_value={"answer": "Rain.", "sources": []})
        turns = await self.run_turns(["Will it rain?"], replies, search=search)

        search.assert_awaited_once_with("Shanghai weather")
        self.assertEqual(len(turns.requests), 2)
        results = {message["tool_call_id"]: message["content"]
                   for message in turns.requests[1]["messages"] if message["role"] == "tool"}
        self.assertIn("Rain.", results["call-search_web"])
        self.assertEqual(turns.spoken, [("Let me check.", "english"), ("Rain in Shanghai.", "english")])
