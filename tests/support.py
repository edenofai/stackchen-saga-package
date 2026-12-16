"""Shared test helpers: stand-in backend, fake speech/completions, an empty People store, and temp copies of the
shipped prompts and settings, so tests never edit the real ones."""

import asyncio
import json
import re
import shutil
import tempfile
from pathlib import Path

from stackchan import llm, visemes
from stackchan.audio import FRAME_BYTES, SAMPLES
from stackchan.memory import People
from stackchan.prompts import Prompts
from stackchan.status import row


ROOT = Path(__file__).resolve().parents[1]


class Backend:
    """Stand-in backend: sessions last until closed, and voice_sample() waits until the test calls hear() or
    stop_listening()."""

    def __init__(self):
        self.models = llm.ModelCatalog()
        self.waiting = asyncio.Event()  # set while voice_sample() waits
        self.heard = None
        self.previews = []
        self.preview_pcm = bytes(FRAME_BYTES)

    async def start(self):
        pass

    async def stop(self):
        pass

    async def session(self, device):
        async for _ in device.events():
            pass

    async def describe(self):
        return [row("Language model", "test-model")]

    async def voice_sample(self):
        self.heard = asyncio.get_running_loop().create_future()
        self.waiting.set()
        try:
            return await self.heard
        finally:
            self.waiting.clear()

    def hear(self, result):
        """End the wait with a voiceprint, or with an exception for voice_sample() to raise."""
        if isinstance(result, BaseException):
            self.heard.set_exception(result)
        else:
            self.heard.set_result(result)

    def stop_listening(self):
        if self.heard is not None and not self.heard.done():
            self.heard.set_result(None)

    async def preview_voice(self, tts, voice, language="english"):
        self.previews.append((tts, voice, language))
        return self.preview_pcm


def unstamped(text):
    """What the user said, without the local time the bridge stamps on it."""
    return re.sub(r"^\[Local time: [^\]]+\]\n", "", text)


class FakeSpeech:
    """Stands in for Qwen3-ASR, Kokoro and ECAPA-TDNN so the pipeline runs without models."""

    def __init__(self):
        self.transcripts, self.heard, self.spoken = [], [], []
        # The voiceprint and seconds of speech every utterance gets, and the (PCM bytes, least) asked for.
        self.voice, self.speech, self.voiceprints = None, 0.5, []
        self.ready = {}
        self.cues = [(visemes.REST, SAMPLES * 2)]  # the mouth poses of each sentence's two frames

    async def load(self):
        pass

    async def transcribe(self, pcm):
        self.heard.append(len(pcm))
        return self.transcripts.pop(0), "english"

    async def synthesize(self, text, language, *, mouth_cues=True):
        self.spoken.append((text, language))
        return bytes(FRAME_BYTES * 2), self.cues if mouth_cues else []

    async def voiceprint(self, pcm, least=None):
        if least is None:
            from stackchan.local import speaker
            least = speaker.MIN_SPEECH
        self.voiceprints.append((len(pcm), least))
        return self.voice, self.speech


def sse(*deltas, finish="stop"):
    """One OpenAI-style streamed completion."""
    chunks = [{"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 0, "model": "test-model",
               "choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas]
    chunks[-1]["choices"][0]["finish_reason"] = finish
    return chunks


def call(name, arguments, index=0, *, call_id=None):
    return {"tool_calls": [{"index": index, "id": call_id or f"call-{name}", "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def make_people(test):
    """An empty People store, in memory."""
    people = People(":memory:")
    test.addCleanup(people.close)
    return people


def temp_folder(test):
    return Path(test.enterContext(tempfile.TemporaryDirectory()))


def make_prompts(test, personality="Test prompt"):
    """A Prompts store over a temp copy of prompts/, with a stand-in personality."""
    folder = temp_folder(test) / "prompts"
    shutil.copytree(ROOT / "prompts", folder)
    (folder / "personality.md").write_text(personality + "\n", encoding="utf-8")
    return Prompts(folder)


def copy_settings(test):
    """A temp copy of settings.json."""
    file = temp_folder(test) / "settings.json"
    shutil.copy(ROOT / "settings.json", file)
    return file
