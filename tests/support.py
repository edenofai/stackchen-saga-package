"""Shared test helpers: stand-in backends, an empty People store, and temp copies of the shipped prompts and settings,
so tests never edit the real ones."""

import asyncio
import shutil
import tempfile
from pathlib import Path

from stackchan.memory import People
from stackchan.prompts import Prompts
from stackchan.status import row


ROOT = Path(__file__).resolve().parents[1]


class Backend:
    """Answers nothing: a robot's session lasts until its socket closes."""
    mic_rate = 16000
    visemes = False

    async def start(self):
        pass

    async def stop(self):
        pass

    async def session(self, device):
        async for _ in device.events():
            pass

    async def describe(self):
        return [row("Mode", "Test")]


class Listener(Backend):
    """Records voices as Local does: voice_sample() waits until the test calls hear(), or until stop_listening()."""

    def __init__(self):
        self.waiting = asyncio.Event()  # set while voice_sample() waits
        self.heard = None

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
