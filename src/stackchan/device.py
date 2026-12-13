"""One XiaoZhi device session: messaging, MCP calls, microphone events, and paced playback."""

import asyncio
import json
import logging
import re
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone

from aiohttp import WSMsgType

from . import visemes
from .audio import Audio, FRAME_BYTES, FRAME_MS, RATE, SAMPLES
from .camera import Camera
from .tools import HEAD


# The firmware leaves listening, and can later sleep, only once the server closes the session. XiaoZhi's own
# server closes it after a goodbye or 120 s without speech; this bridge does the same.
IDLE = 120
GOODBYE = 3  # quiet seconds after StackChan's goodbye, enough for queued audio and a follow-up reply to start


def parse_timezone(value):
    """Interpret one of the firmware's fixed-offset POSIX TZ settings."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"[A-Za-z]{3,}([+-]?)([0-9]{1,2})(?::([0-5][0-9]))?", value)
    if not match:
        return None
    sign, hours, minutes = match.groups()
    magnitude = int(hours) * 60 + int(minutes or 0)
    offset = magnitude if sign == "-" else -magnitude  # POSIX counts hours west of UTC
    if not -12 * 60 <= offset <= 14 * 60:
        return None
    return timezone(timedelta(minutes=offset))


class Device:
    # Seconds of audio kept queued on the device to ride out Wi-Fi stalls. The device queues up to
    # 20 frames (2.4 s) and drops the rest. A tap or wake word lets this queue play out before it listens.
    LEAD = 0.5
    # After "tts start" the device discards audio until its main loop has switched to speaking.
    SETTLE = 0.15

    def __init__(self, ws, hello, vision_url, mic_rate=RATE, device_id=None, visemes=False):
        self.ws = ws
        self.id = device_id or "stackchan"  # XiaoZhi firmware sends its MAC address as Device-Id
        self.session_id = uuid.uuid4().hex
        self.audio = Audio(hello["version"], mic_rate)
        self.timezone = parse_timezone(hello.get("timezone"))
        self.has_mcp = hello.get("features", {}).get("mcp", False)
        # Lip-sync: the backend has mouth cues to send and this robot's firmware asked for them.
        self.visemes = visemes and hello.get("features", {}).get("saga_viseme_v1") is True
        self.camera = Camera(f"{vision_url}/{self.session_id}")
        self.tools = set()
        self.discovered = asyncio.Event()  # set once discover() is done, whatever it found
        self.listening = False
        self.speaking = False
        self.turn_busy = lambda: False  # the backend knows about speech detection and unfinished replies
        self.sent_samples = 0
        self._request_id = 0
        self._pending = {}
        self._pcm = bytearray()  # speech not yet sent, less than a frame unless play() is pacing it
        self._spans = deque()  # ordered (pose, first, last) for the audio in _pcm, on the _pcm_start timeline
        self._pcm_start = 0  # where _pcm[0] falls on the cue timeline, which only advances for a lip-sync robot
        self._play_start = None  # loop time the device began playing this speech, moved later by each stall
        self._tts_start = 0  # loop time "tts start" was sent
        self._stalls = []  # seconds the device sat quiet waiting for audio
        self._epoch = 0  # stop() bumps this, so a play() that began before it stops sending
        self.goodbye = False  # sleep was called: hang up once StackChan has said goodbye
        self.active_at = asyncio.get_running_loop().time()

    def local_now(self):
        """Read the bridge clock in this session's timezone, or use the bridge's local timezone."""
        return datetime.now(timezone.utc).astimezone(self.timezone)

    def note_activity(self):
        """Someone is talking, so the idle countdown starts over."""
        self.active_at = asyncio.get_running_loop().time()

    async def hang_up_when_quiet(self):
        """Close the session after the goodbye, or once nobody has spoken for IDLE seconds."""
        loop = asyncio.get_running_loop()
        while True:
            while (self.speaking or (self.goodbye and self.turn_busy())
                   or loop.time() - self.active_at < (GOODBYE if self.goodbye else IDLE)):
                await asyncio.sleep(0.5)
            if not self.goodbye or HEAD not in self.tools:
                break
            # Centering the head takes a moment; if someone spoke or a reply started meanwhile, wait again.
            quiet_since = self.active_at
            try:
                await self.call_tool(HEAD, yaw=0, pitch=0)
            except Exception as exc:  # A failed or missing servo reply must still allow sleep.
                logging.warning("Could not center the head after goodbye: %r", exc)
            if not self.speaking and not self.turn_busy() and self.active_at == quiet_since:
                break
        logging.info("Ending the conversation %s", "after goodbye" if self.goodbye else f"after {IDLE} s of quiet")
        await self.ws.close()

    async def send(self, kind, **fields):
        await self.ws.send_json({"type": kind, "session_id": self.session_id, **fields})

    async def hello(self):
        features = {"features": {"saga_viseme_v1": True}} if self.visemes else {}
        await self.send("hello", transport="websocket", version=self.audio.version,
                        audio_params={"format": "opus", "sample_rate": RATE,
                                      "channels": 1, "frame_duration": FRAME_MS}, **features)

    async def rpc(self, method, params, timeout=5, *, wait_for_reply=True):
        self._request_id += 1
        key = self._request_id
        future = asyncio.get_running_loop().create_future()
        self._pending[key] = future
        try:
            await self.send("mcp", payload={"jsonrpc": "2.0", "id": key, "method": method, "params": params})
            if not wait_for_reply:
                return  # The device event reader can itself be waiting for interruption cleanup.
            reply = await asyncio.wait_for(future, timeout=timeout)
            if "error" in reply:
                raise ValueError(str(reply["error"]))
            return reply["result"]
        finally:
            self._pending.pop(key, None)

    async def discover(self):
        """Learn which MCP tools the firmware offers. Replies arrive through events()."""
        if not self.has_mcp:
            self.discovered.set()
            return self.tools
        try:
            await self.rpc("initialize", {"protocolVersion": "2024-11-05",
                                          "capabilities": {"vision": self.camera.capability},
                                          "clientInfo": {"name": "stackchan", "version": "0.2"}})
            cursor = ""
            while True:
                page = await self.rpc("tools/list", {"cursor": cursor})
                self.tools.update(entry["name"] for entry in page["tools"])
                if not (cursor := page.get("nextCursor")):
                    break
        except (TimeoutError, ValueError, KeyError) as exc:
            logging.warning("Device tool discovery incomplete: %r", exc)
        finally:
            self.discovered.set()
        return self.tools

    async def call_tool(self, tool, **arguments):
        """Call a firmware tool that answers in JSON, such as self.get_device_status, and return its answer."""
        result = await self.rpc("tools/call", {"name": tool, "arguments": arguments})
        if result.get("isError"):
            raise ValueError(f"{tool} reported an error")
        return json.loads(result["content"][0]["text"])

    async def events(self):
        """Yield ("audio", pcm) while the mic is open, ("listen", mode), ("stop", None), ("abort", None) and
        ("wake", words) when the robot's wake word opened the conversation."""
        async for msg in self.ws:
            if msg.type == WSMsgType.BINARY:
                if self.listening:
                    yield "audio", self.audio.decode(msg.data)
            elif msg.type == WSMsgType.TEXT:
                event = msg.json()
                kind = event.get("type")
                if kind == "mcp":
                    payload = event["payload"]
                    future = self._pending.get(payload.get("id"))
                    if future and not future.done():
                        future.set_result(payload)
                elif kind == "listen" and event.get("state") == "start":
                    self.listening = True
                    self.note_activity()
                    yield "listen", event.get("mode", "auto")
                elif kind == "listen" and event.get("state") == "detect" and event.get("text"):
                    # WakeNet names StackChan's wake word "Hi,Stack Chan"; this text is shown and answered.
                    words = event["text"].replace(",", ", ")
                    logging.info("Woken by %r", words)
                    yield "wake", words
                elif kind == "listen" and event.get("state") == "stop" and self.listening:
                    self.listening = False
                    yield "stop", None
                elif kind == "abort":
                    self.camera.pending = None  # a photo the interrupted turn asked for must not arrive later
                    yield "abort", None
                elif kind == "goodbye":
                    return

    async def start_speaking(self):
        if not self.speaking:
            self.speaking = True
            self.sent_samples = 0
            self._play_start = None
            self._stalls = []
            self._tts_start = asyncio.get_running_loop().time()
            await self.send("tts", state="start")

    async def play(self, pcm, flush=False, cues=()):
        """Send 24 kHz PCM as Opus frames, paced just ahead of real time. flush pads out and sends the last partial
        frame, as where a reply's audio ends. Speech lasts until stop(), so tool calls can run in its gaps.
        cues are the PCM's mouth poses as (pose, samples) runs; a robot with lip-sync gets them in each frame."""
        epoch = self._epoch
        if self.visemes:
            first = self._pcm_start + len(self._pcm) // 2
            for pose, samples in cues:
                self._spans.append((pose, first, first + samples))
                first += samples
        self._pcm.extend(pcm)
        loop = asyncio.get_running_loop()
        while epoch == self._epoch and (len(self._pcm) >= FRAME_BYTES or (flush and self._pcm)):
            frame = bytes(self._pcm[:FRAME_BYTES]).ljust(FRAME_BYTES, b"\0")
            del self._pcm[:FRAME_BYTES]
            # The frame's poses are settled here with its audio, before anything below can wait.
            mouth = None
            if self.visemes:
                mouth = visemes.frame(self._spans, self._pcm_start)
                self._pcm_start += SAMPLES
                while self._spans and self._spans[0][2] <= self._pcm_start:
                    self._spans.popleft()
            await self.start_speaking()
            if self._play_start is None:
                await asyncio.sleep(self._tts_start + self.SETTLE - loop.time())
                if epoch != self._epoch:
                    break
                self._play_start = loop.time()
            elif (idle := loop.time() - self._play_start - self.sent_samples / RATE) > 0:
                self._play_start += idle  # the device played everything and went quiet; this frame starts now
                self._stalls.append(idle)
            await self.ws.send_bytes(self.audio.encode(frame, mouth))
            self.sent_samples += SAMPLES
            queued = self._play_start + self.sent_samples / RATE - loop.time()
            if queued > self.LEAD:
                await asyncio.sleep(queued - self.LEAD)

    def played_samples(self):
        if self._play_start is None:
            return 0
        elapsed = asyncio.get_running_loop().time() - self._play_start
        return min(self.sent_samples, max(0, int(elapsed * RATE)))

    async def stop(self):
        self._epoch += 1
        self._pcm.clear()
        self._spans.clear()
        if self.speaking:
            self.speaking = False
            self.note_activity()
            if self._stalls:
                logging.info("Speech paused %d time(s), %.1fs in all, waiting for the next audio",
                             len(self._stalls), sum(self._stalls))
            if not self.ws.closed:
                await self.send("tts", state="stop")
