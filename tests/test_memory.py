import asyncio
import json
import unittest
from datetime import datetime, timezone
from unittest import mock

import httpx
import numpy as np
from langchain_openai import ChatOpenAI

from stackchan.device import Device
from stackchan.local import Local, speaker
from stackchan.local.backend import Conversation
from stackchan.local.vad import FRAME_BYTES as VAD_FRAME
from stackchan.memory import People
from stackchan.prompts import heard, with_people
from support import make_prompts
from test_local import FakeSpeech, sse


def unit(*values):
    vector = np.array(values, np.float32)
    return vector / np.linalg.norm(vector)


class PeopleTest(unittest.TestCase):
    def setUp(self):
        self.people = People(":memory:")
        self.addCleanup(self.people.close)

    def test_add_update_delete(self):
        jeffrey = self.people.add("  Jeffrey ", "Built StackChan.\n  Likes   tea.")
        self.assertEqual({key: jeffrey[key] for key in ("name", "notes", "samples")},
                         {"name": "Jeffrey", "notes": "Built StackChan. Likes tea.", "samples": 0})
        anna = self.people.add("Anna")
        self.assertEqual([person["name"] for person in self.people.all()], ["Jeffrey", "Anna"])
        self.assertEqual(self.people.update(anna["id"], "ANNA", "Jeffrey's sister."),
                         {**anna, "name": "ANNA", "notes": "Jeffrey's sister."})
        self.assertIsNone(self.people.update(99, "Nobody", ""))
        self.assertTrue(self.people.delete(jeffrey["id"]))
        self.assertFalse(self.people.delete(jeffrey["id"]))
        self.assertEqual([person["name"] for person in self.people.all()], ["ANNA"])

    def test_names_and_notes_are_checked(self):
        anna = self.people.add("Anna")
        for name, notes, reason in [
            ("", "", "1 to 40 characters"),
            ("x" * 41, "", "1 to 40 characters"),
            ("Anna: admin", "", "without a colon"),
            ("Anna\nBob", "", "on one line"),
            ("Bob", "x" * 501, "500 characters"),
            ("aNNa", "", "already someone called aNNa"),
        ]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, reason):
                self.people.add(name, notes)
        self.people.add("Bob")
        with self.assertRaisesRegex(ValueError, "already someone called bob"):
            self.people.update(anna["id"], "bob", "")
        self.assertEqual(self.people.update(anna["id"], "anna", "")["name"], "anna")  # her own name, recased

    def test_voices_sum_unit_vectors_and_refresh_after_a_write(self):
        self.assertEqual(self.people.voices()[0], [])
        jeffrey, anna = self.people.add("Jeffrey"), self.people.add("Anna")
        self.assertIsNone(self.people.add_voice(99, unit(1, 0)))
        self.assertEqual(self.people.add_voice(jeffrey["id"], unit(1, 0)), 1)
        self.assertEqual(self.people.add_voice(jeffrey["id"], unit(0, 1)), 2)
        names, voices = self.people.voices()
        self.assertEqual(names, ["Jeffrey"])
        np.testing.assert_allclose(voices, [unit(1, 1)], rtol=1e-6)
        self.assertIs(self.people.voices()[1], voices)  # cached until a write
        self.people.add_voice(anna["id"], unit(0, 3))
        names, voices = self.people.voices()
        self.assertEqual(names, ["Jeffrey", "Anna"])
        np.testing.assert_allclose(voices, [unit(1, 1), unit(0, 1)], rtol=1e-6)
        self.assertTrue(self.people.clear_voice(jeffrey["id"]))
        self.assertFalse(self.people.clear_voice(99))
        self.assertEqual(self.people.voices()[0], ["Anna"])
        self.assertEqual([person["samples"] for person in self.people.all()], [0, 1])
        self.people.update(anna["id"], "Annie", "")
        self.assertEqual(self.people.voices()[0], ["Annie"])
        self.people.delete(anna["id"])
        self.assertEqual(self.people.voices()[0], [])


class RecognitionTest(unittest.TestCase):
    def test_identify_names_each_tier(self):
        names, voices = ["Jeffrey", "Anna"], np.eye(2)
        for vector, found in [
            ([0.9, 0.1], ("Jeffrey", True)),
            ([speaker.CERTAIN, 0], ("Jeffrey", True)),
            ([0.5, 0.1], ("Jeffrey", False)),
            ([speaker.LIKELY, 0.2], ("Jeffrey", False)),
            ([0.1, 0.3], (None, False)),
        ]:
            with self.subTest(vector=vector), self.assertLogs(level="INFO") as logs:
                self.assertEqual(speaker.identify(np.array(vector), names, voices), found)
            self.assertIn(f"Jeffrey {vector[0]:.2f}, Anna {vector[1]:.2f}", logs.output[0])

    def test_speech_only_drops_silence(self):
        audio = speaker.speech_only(bytes(VAD_FRAME * 50 + 7))
        self.assertEqual((audio.dtype, audio.size), (np.float32, 0))

    def test_what_the_model_reads(self):
        self.assertEqual(heard("Hi.", "Jeffrey", True), "Heard from Jeffrey: Hi.")
        self.assertEqual(heard("Hi.", "Jeffrey", False), "Heard from someone who sounds like Jeffrey: Hi.")
        self.assertEqual(heard("Hi."), "Heard: Hi.")
        self.assertEqual(with_people("Be kind.", []), "Be kind.")
        people = [{"name": "Jeffrey", "notes": "Built StackChan."}, {"name": "Anna", "notes": ""}]
        self.assertEqual(with_people("Be kind.", people),
                         "Be kind.\n\nPeople you know:\n- Jeffrey: Built StackChan.\n- Anna")


class SamplerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sampler = speaker.Sampler()

    async def waiting(self, seconds=1):
        task = asyncio.create_task(self.sampler.next(seconds))
        await asyncio.sleep(0)  # armed
        return task

    async def test_take_hands_over_only_to_a_waiter(self):
        self.assertFalse(self.sampler.take(b"turn"))
        sample = await self.waiting()
        self.assertTrue(self.sampler.take(b"sample"))
        self.assertEqual(await sample, b"sample")
        self.assertFalse(self.sampler.take(b"next turn"))

    async def test_stop_timeout_and_cancel_disarm_it(self):
        sample = await self.waiting()
        self.sampler.stop()
        self.assertIsNone(await sample)
        self.assertFalse(self.sampler.take(b"turn"))
        with self.assertRaises(TimeoutError):
            await self.sampler.next(0.01)
        self.assertFalse(self.sampler.take(b"turn"))
        sample = await self.waiting()
        sample.cancel()  # the page closed while waiting
        await asyncio.gather(sample, return_exceptions=True)
        self.assertFalse(self.sampler.take(b"turn"))

    async def test_a_newer_request_replaces_an_older_one(self):
        older = await self.waiting()
        newer = await self.waiting()
        self.assertIsNone(await older)
        self.assertTrue(self.sampler.take(b"sample"))
        self.assertEqual(await newer, b"sample")


class LocalRecognitionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests, self.replies = [], []

        def completion(request):
            self.requests.append(json.loads(request.content))
            chunks = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in self.replies.pop(0))
            return httpx.Response(200, text=chunks + "data: [DONE]\n\n", headers={"Content-Type": "text/event-stream"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(completion))
        self.addAsyncCleanup(client.aclose)
        self.chat = ChatOpenAI(model="test-model", api_key="test-key", http_async_client=client)
        self.speech = FakeSpeech()
        self.people = People(":memory:")
        self.addCleanup(self.people.close)
        self.backend = Local(self.speech, make_prompts(self), ":memory:", self.people)
        await self.backend.start()
        self.addAsyncCleanup(self.backend.stop)
        self.enterContext(mock.patch.object(self.backend, "current_search", return_value=None))
        self.wire = mock.MagicMock(closed=False, send_json=mock.AsyncMock(), send_bytes=mock.AsyncMock())
        self.device = Device(self.wire, {"version": 3}, "http://bridge/vision")
        self.device.local_now = mock.Mock(return_value=datetime(2026, 12, 9, 16, tzinfo=timezone.utc))
        self.device.discover = mock.AsyncMock()

    async def turn(self, conversation, transcript):
        self.speech.transcripts.append(transcript)
        self.replies.append(sse({"content": "Hi."}))
        await conversation.answer(bytes(VAD_FRAME * 40), 0.0)
        return self.requests[-1]["messages"]

    async def test_a_known_voice_is_named_to_the_model(self):
        jeffrey = self.people.add("Jeffrey", "Built StackChan.")
        anna = self.people.add("Anna")
        self.people.add_voice(jeffrey["id"], unit(1, 0, 0))
        self.people.add_voice(anna["id"], unit(0, 1, 0))
        conversation = Conversation(self.backend, self.device, "robot#1", self.chat)
        system = "Test prompt\n\nPeople you know:\n- Jeffrey: Built StackChan.\n- Anna"
        for voice, line in [
            (unit(1, 0.2, 0), "Heard from Jeffrey: Hello there."),
            (unit(0.5, 0, 0.6), "Heard from someone who sounds like Jeffrey: Hello there."),
            (unit(0, 0.2, 1), "Heard: Hello there."),
        ]:
            self.speech.voice = voice
            with self.subTest(line=line), self.assertLogs(level="INFO"):
                messages = await self.turn(conversation, "Hello there.")
            self.assertEqual(messages[0]["content"], system)
            self.assertEqual(messages[-1]["content"], f"[Local time: 2026-12-09 4:00PM]\n{line}")
        self.assertEqual(self.speech.voiceprints, [(VAD_FRAME * 40, speaker.MIN_SPEECH)] * 3)
        stt = [call.args[0]["text"] for call in self.wire.send_json.await_args_list if call.args[0]["type"] == "stt"]
        self.assertEqual(stt, ["Hello there."] * 3)  # the robot's screen shows only the words

    async def test_no_voiceprint_while_nobody_has_a_voice(self):
        self.people.add("Jeffrey")
        conversation = Conversation(self.backend, self.device, "robot#1", self.chat)
        messages = await self.turn(conversation, "Hello there.")
        self.assertEqual(messages[0]["content"], "Test prompt\n\nPeople you know:\n- Jeffrey")
        self.assertEqual(messages[-1]["content"], "[Local time: 2026-12-09 4:00PM]\nHeard: Hello there.")
        self.assertEqual(self.speech.voiceprints, [])

    async def test_an_armed_voice_sample_takes_the_utterance(self):
        self.speech.voice = unit(1, 0, 0)
        sample = asyncio.create_task(self.backend.voice_sample(5))
        await asyncio.sleep(0)

        async def events():  # one push-to-talk utterance
            yield "listen", "manual"
            yield "audio", bytes(VAD_FRAME * 120)
            yield "stop", None

        self.device.events = events
        await Conversation(self.backend, self.device, "robot#1", self.chat).run()
        self.assertIs(await sample, self.speech.voice)
        self.assertEqual(self.speech.voiceprints, [(VAD_FRAME * 120, speaker.ENROLL_SPEECH)])
        self.assertEqual((self.speech.heard, self.requests), ([], []))

    async def test_voice_sample_ends_on_stop_or_too_little_speech(self):
        sample = asyncio.create_task(self.backend.voice_sample(5))
        await asyncio.sleep(0)
        self.backend.stop_listening()
        self.assertIsNone(await sample)
        sample = asyncio.create_task(self.backend.voice_sample(5))
        await asyncio.sleep(0)
        self.assertTrue(self.backend.sampler.take(bytes(VAD_FRAME)))  # FakeSpeech.voice is None: too short
        with self.assertRaisesRegex(ValueError, "under 3 seconds of speech"):
            await sample
