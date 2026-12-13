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
from stackchan.local.vad import FRAME_BYTES as VAD_FRAME, RATE as MIC_RATE
from stackchan.prompts import HEARD, heard, with_people
from support import make_people, make_prompts
from test_local import FakeSpeech, sse


def unit(*values):
    vector = np.array(values, np.float32)
    return vector / np.linalg.norm(vector)


def voiced(seconds):
    """PCM that WebRTC VAD hears as speech: a 120 Hz tone rich in harmonics, like a voice."""
    t = np.arange(int(seconds * MIC_RATE)) / MIC_RATE
    wave = sum(np.sin(2 * np.pi * 120 * k * t) / k for k in range(1, 25))
    return (wave / np.abs(wave).max() * 12000).astype("<i2").tobytes()


QUIET = bytes(VAD_FRAME * 60)  # 1.8 s, past the pause that ends a recording


class PeopleTest(unittest.TestCase):
    def setUp(self):
        self.people = make_people(self)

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
        self.assertEqual(self.people.add_voice(jeffrey["id"], unit(0, 1), replace=True), 1)  # a new recording
        np.testing.assert_allclose(self.people.voices()[1], [unit(0, 1), unit(0, 1)], rtol=1e-6)
        self.assertEqual([person["samples"] for person in self.people.all()], [1, 1])
        self.people.update(anna["id"], "Annie", "")
        self.assertEqual(self.people.voices()[0], ["Jeffrey", "Annie"])
        self.people.delete(anna["id"])
        self.assertEqual(self.people.voices()[0], ["Jeffrey"])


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
                         f"Be kind.\n\nPeople you know:\n- Jeffrey: Built StackChan.\n- Anna\n\n{HEARD}")
        self.assertIn('"Heard:" alone means you can\'t tell who is speaking, so don\'t call them by name', HEARD)


class RecorderTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.recorder = speaker.Recorder()
        self.enterContext(self.assertLogs(level="INFO"))

    async def recording(self):
        task = asyncio.create_task(self.recorder.record())
        await asyncio.sleep(0)  # started
        return task

    async def test_records_from_the_first_robot_until_the_pause_after_speech(self):
        self.assertFalse(self.recorder.hear("robot", voiced(1)))  # no recording: the audio is a turn's
        sample = await self.recording()
        self.assertTrue(self.recorder.hear("robot", bytes(VAD_FRAME * 20) + voiced(2)))
        self.assertFalse(self.recorder.hear("other robot", voiced(1)))
        self.assertTrue(self.recorder.hear("robot", bytes(VAD_FRAME * 30)))  # a breath does not end it
        self.assertFalse(sample.done())
        self.assertTrue(self.recorder.hear("robot", QUIET))
        self.assertGreater(len(await sample), len(voiced(2)))
        self.assertFalse(self.recorder.hear("robot", voiced(1)))

    async def test_says_whether_a_robot_listened_or_nobody_spoke(self):
        with mock.patch.object(speaker, "WAIT", 0.05):
            with self.assertRaisesRegex(TimeoutError, "StackChan isn't listening"):
                await self.recorder.record()
            sample = await self.recording()
            self.recorder.hear("robot", bytes(VAD_FRAME * 10))
            with self.assertRaisesRegex(TimeoutError, "StackChan heard no speech"):
                await sample
            sample = await self.recording()
            self.recorder.hear("robot", voiced(1))  # once someone reads, the sentence may take LONGEST
            await asyncio.sleep(0.1)
            self.assertFalse(sample.done())
            self.recorder.stop()
            self.assertIsNone(await sample)

    async def test_stop_a_newer_recording_or_cancel_ends_it(self):
        older = await self.recording()
        newer = await self.recording()
        self.assertIsNone(await older)
        self.recorder.stop()
        self.assertIsNone(await newer)
        sample = await self.recording()
        sample.cancel()  # the page disconnected
        await asyncio.gather(sample, return_exceptions=True)
        self.assertFalse(self.recorder.hear("robot", voiced(1)))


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
        self.people = make_people(self)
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
        system = f"Test prompt\n\nPeople you know:\n- Jeffrey: Built StackChan.\n- Anna\n\n{HEARD}"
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
        self.assertEqual(messages[0]["content"], f"Test prompt\n\nPeople you know:\n- Jeffrey\n\n{HEARD}")
        self.assertEqual(messages[-1]["content"], "[Local time: 2026-12-09 4:00PM]\nHeard: Hello there.")
        self.assertEqual(self.speech.voiceprints, [])

    async def test_a_recording_takes_the_audio_in_place_of_a_turn(self):
        self.speech.voice, self.speech.speech = unit(1, 0, 0), 4.2
        sample = asyncio.create_task(self.backend.voice_sample())
        await asyncio.sleep(0)

        async def events():
            yield "listen", "auto"
            yield "audio", voiced(4) + QUIET  # the sentence read for the Memory page
            yield "audio", voiced(1)  # then the conversation hears again, with nothing left over from it
            yield "stop", None

        self.device.events = events
        with self.assertLogs(level="INFO") as logs:
            self.speech.transcripts.append("")
            await Conversation(self.backend, self.device, "robot#1", self.chat).run()
        self.assertEqual(await sample, (self.speech.voice, 4.2))
        self.assertEqual([least for _, least in self.speech.voiceprints], [speaker.ENROLL_SPEECH])
        self.assertEqual(self.speech.heard, [len(voiced(1)) // VAD_FRAME * VAD_FRAME])
        self.assertIn("Heard no words in 1.0s of audio", "\n".join(logs.output))
        self.assertEqual(self.requests, [])

    async def test_voice_sample_ends_on_stop_or_too_little_speech(self):
        sample = asyncio.create_task(self.backend.voice_sample())
        await asyncio.sleep(0)
        self.backend.stop_listening()
        self.assertIsNone(await sample)
        sample = asyncio.create_task(self.backend.voice_sample())
        await asyncio.sleep(0)
        self.assertTrue(self.backend.recorder.hear("robot", voiced(1) + QUIET))  # FakeSpeech: 0.5 s of speech
        with self.assertRaisesRegex(ValueError, "heard 0.5 seconds of speech and needs 3"):
            await sample
