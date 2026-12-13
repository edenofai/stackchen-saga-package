"""Check Local turn decisions using macOS speech and a simulated robot on one WebSocket."""

import argparse
import asyncio
import json
import logging
import shutil
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import opuslib_next as opus
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from stackchan.local import Local, Speech
from stackchan.local.backend import Conversation
from stackchan.local.vad import RATE as MIC_RATE
from stackchan.memory import People
from stackchan.prompts import Prompts
from stackchan.server import make_app
from stackchan.settings import settings
from stackchan.tools import NATIVE_GESTURES


CASES = (
    ("Overheard request", "Alex, what's tomorrow's weather?", "stay_quiet"),
    ("Mentioned by name", "Maya, do you think StackChan can see us?", "stay_quiet"),
    ("Direct request", "StackChan, please ask me which city I live in.", "speak"),
    ("Overheard during a conversation", "Alex, please turn off the light.", "stay_quiet"),
    ("Short follow-up", "Shanghai.", "speak"),
    ("Silent nod", "StackChan, give me a silent nod of your head.", "nod"),
)
MIC_SAMPLES = MIC_RATE * 60 // 1000  # 60 ms Opus frames, as the robot sends
LEAD_MS = 300
TAIL_MS = 1400  # longer than the Local endpointer's closing silence


def speech_clip(text, path, voice):
    """16 kHz mono PCM of a macOS voice saying text, padded with silence."""
    subprocess.run(["say", "-v", voice, "-o", str(path), text], check=True, timeout=20)
    pcm = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(MIC_RATE), "-f", "s16le", "-"],
        capture_output=True, check=True, timeout=20,
    ).stdout
    return bytes(MIC_RATE * 2 * LEAD_MS // 1000) + pcm + bytes(MIC_RATE * 2 * TAIL_MS // 1000)


async def send_audio(socket, mic, pcm):
    for start in range(0, len(pcm), MIC_SAMPLES * 2):
        frame = pcm[start:start + MIC_SAMPLES * 2].ljust(MIC_SAMPLES * 2, b"\0")
        packet = mic.encode(frame, MIC_SAMPLES)
        await socket.send_bytes(struct.pack("!BBH", 0, 0, len(packet)) + packet)


async def answer_rpc(socket, rpc, result):
    await socket.send_json({"type": "mcp", "payload": {"id": rpc["id"], "result": result}})


async def check_output(socket, expected):
    quiet = expected in ("stay_quiet", "nod")
    frames = nods = 0
    speech_events = set()
    async with asyncio.timeout(45):
        while True:
            message = await socket.receive()
            if message.type == WSMsgType.BINARY:
                frames += 1
            elif message.type == WSMsgType.TEXT:
                event = message.json()
                if event["type"] == "test_turn_done":
                    calls = event["calls"]
                    if quiet and (frames or speech_events):
                        raise AssertionError(f"Silent turn sent {frames} audio frames and {sorted(speech_events)} "
                                             f"events after calling {calls!r}")
                    if quiet and "stay_quiet" not in calls:
                        raise AssertionError(f"Expected stay_quiet(), received {calls!r}")
                    if expected == "nod" and nods != 1:
                        raise AssertionError(f"Expected one silent nod, got {nods}")
                    if not quiet and not frames:
                        raise AssertionError("The reply ended without any audio frames")
                    return frames, nods
                if event["type"] == "mcp":
                    rpc = event["payload"]
                    if rpc["params"]["name"] != NATIVE_GESTURES["nod"]:
                        raise AssertionError(f"Unexpected robot call: {rpc['params']['name']}")
                    nods += 1
                    await answer_rpc(socket, rpc, {"content": [{"text": json.dumps({"state": "done"})}]})
                elif event["type"] in ("stt", "tts"):
                    speech_events.add(event["type"])
            else:
                raise AssertionError(f"The robot connection ended with {message.type.name}")


async def run_cases(backend, clips):
    answer = Conversation.answer
    last_heard = None

    async def observe(self, *args):
        nonlocal last_heard
        await answer(self, *args)
        state = await self.agent().aget_state(self.config)
        # The tool calls made since the newest user message, or none if no new one was saved (ASR heard nothing).
        calls = []
        for message in reversed(state.values.get("messages", [])):
            if message.type == "human":
                if message.id == last_heard:
                    calls.clear()
                last_heard = message.id
                break
            if message.type == "ai":
                calls.extend(call["name"] for call in message.tool_calls)
        # A pause on the wire may be a model follow-up. Signal when the turn has actually finished.
        await self.device.send("test_turn_done", calls=calls)

    app = make_app("spoken-turn-test", backend)
    headers = {"Authorization": "Bearer spoken-turn-test", "Device-Id": "spoken-turn-test"}
    with patch.object(Conversation, "answer", observe):
        async with TestClient(TestServer(app)) as client, client.ws_connect("/xiaozhi/ws", headers=headers) as socket:
            await socket.send_json({"type": "hello", "transport": "websocket", "version": 3, "features": {"mcp": True},
                                    "audio_params": {"format": "opus", "channels": 1, "sample_rate": MIC_RATE}})
            if (await socket.receive_json(timeout=10))["type"] != "hello":
                raise AssertionError("The gateway did not complete the robot handshake")
            await answer_rpc(socket, (await socket.receive_json(timeout=5))["payload"], {})
            await answer_rpc(socket, (await socket.receive_json(timeout=5))["payload"],
                             {"tools": [{"name": NATIVE_GESTURES["nod"]}]})
            await socket.send_json({"type": "listen", "state": "start", "mode": "auto"})
            mic = opus.Encoder(MIC_RATE, 1, "voip")
            for (label, text, expected), pcm in zip(CASES, clips, strict=True):
                print(f"  {label} — {text}", flush=True)
                await send_audio(socket, mic, pcm)
                frames, nods = await check_output(socket, expected)
                print(f"  PASS {expected}, {frames} audio frames, {nods} nods", flush=True)


async def main(voice):
    prompts = Prompts(settings.path("prompts"))
    with TemporaryDirectory(prefix="stackchan-spoken-test-") as temporary:
        folder = Path(temporary)
        clips = [speech_clip(text, folder / f"{index}.aiff", voice) for index, (_, text, _) in enumerate(CASES)]
        speech = Speech(settings.path("models"))
        try:
            await run_cases(Local(speech, prompts, folder / "memory.sqlite", People(":memory:")), clips)
        finally:
            speech.pool.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice", default="Samantha", help="macOS voice used to generate the input clips")
    args = parser.parse_args()
    if not shutil.which("say") or not shutil.which("ffmpeg"):
        parser.error("The test needs macOS say and ffmpeg.")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for name in ("aiohttp.access", "httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    asyncio.run(main(args.voice))
