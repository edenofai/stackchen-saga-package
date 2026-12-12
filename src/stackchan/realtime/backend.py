"""OpenAI Realtime backend: device audio streams straight to gpt-realtime over a WebSocket."""

import asyncio
import base64
import json
import logging
from collections import deque
from uuid import uuid4

from aiohttp import ClientSession, ClientTimeout, WSMsgType

from ..audio import RATE
from ..battery import says_level, spell_level
from ..prompts import with_local_time
from ..settings import settings
from ..status import row
from ..tools import Toolbox
from . import search


URL = "wss://api.openai.com/v1/realtime"
SILENCE_MS = 850  # silence that ends the user's turn, measured by OpenAI's server VAD


def b64(data):
    return base64.b64encode(data).decode("ascii")


PUSH_TO_TALK_TAIL = b64(bytes(RATE * 2 * (SILENCE_MS + 150) // 1000))  # silence past SILENCE_MS for cut-off turns


async def read_reminder(api):
    """The battery reminder's (transcript, PCM), once Realtime has finished it."""
    pcm, transcript = bytearray(), ""
    async for msg in api:
        if msg.type != WSMsgType.TEXT:
            break
        event = msg.json()
        kind = event["type"]
        if kind == "response.output_audio.delta":
            pcm.extend(base64.b64decode(event["delta"]))
        elif kind == "response.output_audio_transcript.done":
            transcript = event["transcript"]
        elif kind == "response.done":
            if event["response"]["status"] == "completed" and pcm:
                return transcript, bytes(pcm)
            break
        elif kind == "error":
            break
    raise RuntimeError("Realtime did not finish the battery reminder")


class Realtime:
    mic_rate = RATE
    visemes = False  # the API sends audio without phonemes, so the robot moves its mouth on its own

    def __init__(self, key, prompts, api_url=URL, responses_url=search.URL):
        self.key, self.prompts = key, prompts
        self.api_url, self.responses_url = api_url, responses_url

    async def start(self):
        pass

    async def stop(self):
        pass

    def connect(self, client):
        return client.ws_connect(self.api_url, params={"model": settings.realtime.model},
                                 headers={"Authorization": f"Bearer {self.key}"})

    async def battery_speech(self, instructions, facts, level):
        # A desk reminder can arrive without an open conversation, so it opens its own socket.
        async with ClientSession() as client, self.connect(client) as api:
            await api.send_json({"type": "response.create", "response": {
                "conversation": "none", "output_modalities": ["audio"],
                "instructions": spell_level(level, instructions),
                "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": facts}]}],
                "audio": {"output": {"voice": settings.realtime.voice, "format": {"type": "audio/pcm", "rate": RATE}}},
            }})
            line, pcm = await read_reminder(api)
        if not says_level(level, line):
            raise ValueError(f"Realtime reminder did not open with the measured {level}% battery level")
        return line, pcm

    async def describe(self):
        """The rows Home shows about this backend."""
        realtime = settings.realtime
        search_row = (row("Web search", "OpenAI", f"Looked up by {search.MODEL}")
                      if settings.tools.search_web else row("Web search", "Disabled"))
        return [row("Mode", "OpenAI Realtime"), row("Model", realtime.model), row("Voice", realtime.voice),
                search_row]

    async def session(self, device):
        realtime = settings.realtime
        async with ClientSession(timeout=ClientTimeout(total=None, sock_connect=15)) as client:
            async with self.connect(client) as api:
                logging.info("Device connected to %s", realtime.model)
                self.prompts.reload()  # prompts edited since the last conversation apply from this one
                enabled = settings.tools

                async def lookup(query):
                    today = (conversation.turn_time or device.local_now()).date()
                    return await search.web_search(client, self.responses_url, self.key, query, today)

                toolbox = Toolbox(device, self.prompts, lookup if enabled.search_web else None, enabled=enabled)
                conversation = Conversation(device, api, toolbox, realtime.voice)
                await conversation.run()


class Conversation:
    def __init__(self, device, api, toolbox, voice):
        self.device, self.api, self.toolbox, self.voice = device, api, toolbox, voice
        self.system = toolbox.instructions()
        self.response_id = None
        self.user_speaking = False
        self.turn_item = None
        self.turn_time = None
        self.turns = deque()
        self.followup_pending = False
        self.reply_context = []
        self.reply_in_flight = False
        self.interrupted = False  # applies to the one requested response, including before its ID arrives
        self.buffered_audio = {}  # PCM by item ID until the response's tool choices are known
        # Complete audio items are played independently while tools run. A None ID ends speech.
        self.audio = asyncio.Queue()
        self.item_id = None  # the audio item playing
        self.item_start = 0  # samples of this speech sent before that item
        self.calls = []  # the tasks running a response's tool calls, for an abort to cancel
        device.turn_busy = lambda: (self.user_speaking or bool(self.turns) or self.followup_pending
                                    or self.reply_in_flight or self.item_id is not None
                                    or not self.audio.empty())

    async def configure(self):
        pcm = {"type": "audio/pcm", "rate": RATE}
        await self.api.send_json({"type": "session.update", "session": {
            "type": "realtime", "output_modalities": ["audio"],
            "instructions": self.system,
            "tools": self.tools(),
            "audio": {"input": {"format": pcm, "turn_detection": {
                "type": "server_vad", "silence_duration_ms": SILENCE_MS, "interrupt_response": False,
                "create_response": False}},
                "output": {"format": pcm, "voice": self.voice}},
        }})

    def tools(self):
        return [{"type": "function", **tool} for tool in self.toolbox.specs()]

    async def enable_device_tools(self):
        if await self.device.discover():
            await self.api.send_json({"type": "session.update",
                                      "session": {"type": "realtime", "tools": self.tools()}})

    async def interrupt(self):
        cancel_id = self.response_id if not self.interrupted else None
        self.interrupted = self.reply_in_flight
        for task in self.calls:
            task.cancel()
        # Generation can finish well before paced playback. Drop everything still waiting to be spoken.
        self.buffered_audio.clear()
        queued = []
        while not self.audio.empty():
            queued_id, _ = self.audio.get_nowait()
            if queued_id is not None:
                queued.append(queued_id)
        self.reply_context[:] = [item for item in self.reply_context if item not in queued]
        item_id, self.item_id = self.item_id, None
        heard = max(0, self.device.played_samples() - self.item_start) if item_id and self.device.speaking else 0
        await self.device.stop()
        if cancel_id:
            await self.api.send_json({"type": "response.cancel", "response_id": cancel_id})
        if item_id:
            await self.api.send_json({"type": "conversation.item.truncate", "item_id": item_id, "content_index": 0,
                                      "audio_end_ms": heard * 1000 // RATE})
        for queued_id in queued:
            await self.delete_item(queued_id)

    async def read_device(self):
        async for kind, data in self.device.events():
            if kind == "audio":
                await self.api.send_json({"type": "input_audio_buffer.append", "audio": b64(data)})
            elif kind == "stop":
                await self.api.send_json({"type": "input_audio_buffer.append", "audio": PUSH_TO_TALK_TAIL})
            elif kind == "abort":
                await self.interrupt()
            elif kind == "wake":
                await self.greet(data)

    async def greet(self, words):
        """Answer the wake word, which the robot recognized itself, as the user's first line."""
        heard_at = self.device.local_now()
        item_id = await self.create_item(type="message", role="user", content=[{"type": "input_text", "text": words}])
        self.turns.append((item_id, heard_at))
        await self.reply_if_ready()

    async def create_item(self, **item):
        item_id = uuid4().hex
        await self.api.send_json({"type": "conversation.item.create", "item": {"id": item_id, **item}})
        return item_id

    async def delete_item(self, item_id):
        if item_id in self.reply_context:
            self.reply_context.remove(item_id)
        await self.api.send_json({"type": "conversation.item.delete", "item_id": item_id})

    async def play(self):
        """Play reply audio in order. StackChan keeps speaking through a reply's calls into the reply to them."""
        while True:
            item_id, pcm = await self.audio.get()
            if item_id is None:
                self.item_id = None
                await self.device.stop()
                continue
            self.item_id = item_id
            self.item_start = self.device.sent_samples if self.device.speaking else 0
            await self.toolbox.speaking()  # the answer to a lookup clears its face
            if self.item_id != item_id:  # interrupted while sending the expression
                continue
            await self.device.play(pcm, flush=True)
            self.item_id = None  # all sent, so there is nothing left to truncate

    async def call_tools(self, calls):
        """Run a response's calls together and send their results in order.

        Movements and the photo take turns, in order, in the Toolbox,
        and an abort cancels the calls still running. Return whether the turn continued."""
        self.calls = [asyncio.create_task(self.toolbox.call(call["name"], call["arguments"])) for call in calls]
        await asyncio.gather(*self.calls, return_exceptions=True)  # each task's outcome is read below
        for call, task in zip(calls, self.calls):
            result, image = ({"error": "Interrupted by the user"}, None) if task.cancelled() else task.result()
            if image and self.interrupted:  # the user aborted once the photo was taken
                result = {"error": "Interrupted by the user"}
            elif image:
                item_id = await self.create_item(type="message", role="user",
                                                 content=[{"type": "input_image", "image_url": image}])
                self.reply_context.append(item_id)
                logging.info("Forwarded requested camera photo to Realtime")
            item_id = await self.create_item(type="function_call_output", call_id=call["call_id"],
                                             output=json.dumps(result, ensure_ascii=False))
            self.reply_context.append(item_id)
        self.calls.clear()
        return not self.interrupted

    async def reply_if_ready(self):
        if self.user_speaking or self.reply_in_flight:
            return
        if self.followup_pending:
            self.followup_pending = False
        elif self.turns:
            self.turn_item, self.turn_time = self.turns.popleft()
            self.reply_context.append(self.turn_item)
            self.toolbox.begin_turn()
        else:
            return
        self.reply_in_flight = True
        # Server VAD adds audio to history before the bridge sees the commit event.
        await self.api.send_json({"type": "response.create", "response": {
            "instructions": with_local_time(self.system, self.turn_time or self.device.local_now()),
            "input": [{"type": "item_reference", "id": item_id} for item_id in self.reply_context],
        }})

    async def finish_response(self, response):
        self.response_id = None
        if response["status"] == "failed":
            raise RuntimeError(f"Response failed: {response.get('status_details')}")
        pcm, self.buffered_audio = self.buffered_audio, {}
        calls = [item for item in response["output"] if item["type"] == "function_call"]
        completed = response["status"] == "completed" and not self.interrupted
        quiet = any(call["name"] == "stay_quiet" for call in calls)
        dismiss = completed and quiet and len(calls) == 1 and self.turn_item is not None
        discarded = [self.turn_item] if dismiss else []
        self.turn_item = None
        for item in response["output"]:
            if item["type"] == "message" and item.get("role") == "assistant":
                if completed and not quiet and item["id"] in pcm:
                    self.reply_context.append(item["id"])
                else:
                    discarded.append(item["id"])
            elif item["type"] == "function_call":
                if completed and not dismiss:
                    self.reply_context.append(item["id"])
                else:
                    discarded.append(item["id"])
        if completed and not quiet:
            for item_id, audio in pcm.items():
                self.audio.put_nowait((item_id, bytes(audio)))
        tools_finished = False
        if completed and calls and not dismiss:
            tools_finished = await self.call_tools(calls)
        for item_id in discarded:
            await self.delete_item(item_id)
        if not self.interrupted:
            needs_reply = not pcm or any(call["name"] in ("search_web", "take_photo") for call in calls)
            self.followup_pending = tools_finished and not quiet and needs_reply
            if not self.followup_pending:
                self.audio.put_nowait((None, b""))
        self.reply_in_flight = self.interrupted = False
        await self.reply_if_ready()

    async def read_api(self):
        async for msg in self.api:
            if msg.type != WSMsgType.TEXT:
                continue
            event = msg.json()
            kind = event["type"]
            if kind == "input_audio_buffer.speech_started":
                self.user_speaking = True
                self.device.note_activity()
            elif kind == "input_audio_buffer.committed":
                self.user_speaking = False
                self.turns.append((event["item_id"], self.device.local_now()))
                self.device.note_activity()
                await self.reply_if_ready()
            elif kind == "response.created":
                self.response_id = event["response"]["id"]
                self.reply_in_flight = True
                if self.interrupted:
                    await self.api.send_json({"type": "response.cancel", "response_id": self.response_id})
            elif kind == "response.output_audio.delta":
                if not self.interrupted and event["response_id"] == self.response_id:
                    self.buffered_audio.setdefault(event["item_id"], bytearray()).extend(base64.b64decode(event["delta"]))
            elif kind == "response.done":
                response = event["response"]
                if response["id"] == self.response_id:
                    await self.finish_response(response)
            elif kind == "conversation.item.deleted":
                item_id = event["item_id"]
                if item_id in self.reply_context:
                    self.reply_context.remove(item_id)
            elif kind == "error":
                error = event["error"]
                if error.get("code") != "response_cancel_not_active":
                    raise RuntimeError(f"Realtime API: {error.get('message')}")

    async def run(self):
        await self.configure()
        readers = [asyncio.create_task(self.read_device()), asyncio.create_task(self.read_api())]
        tasks = [*readers, asyncio.create_task(self.play()), asyncio.create_task(self.enable_device_tools())]
        try:
            active = set(tasks)
            while active:
                done, active = await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                if done.intersection(readers):
                    break
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
