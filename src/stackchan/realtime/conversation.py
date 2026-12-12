"""One Realtime conversation: the robot's audio and events go to gpt-realtime, and its replies come back to play."""

import asyncio
import base64
import json
import logging
from collections import deque
from uuid import uuid4

from aiohttp import WSMsgType

from ..audio import RATE
from ..prompts import with_local_time
from ..tools import ANSWERED_TOOLS


SILENCE_MS = 850  # silence that ends the user's turn, measured by OpenAI's server VAD


def b64(data):
    return base64.b64encode(data).decode("ascii")


PUSH_TO_TALK_TAIL = b64(bytes(RATE * 2 * (SILENCE_MS + 150) // 1000))  # silence past SILENCE_MS for cut-off turns


class Conversation:
    def __init__(self, device, api, toolbox, voice, system):
        self.device, self.api, self.toolbox, self.voice, self.system = device, api, toolbox, voice, system
        self.response_id = None
        self.user_speaking = False
        self.turns = deque()  # (input item ID, local time heard) of turns committed but not yet answered
        self.turn_item = None  # the input the response in flight answers; None for a tool follow-up
        self.turn_time = None
        self.followup_pending = False
        # The item IDs each response.create sends as its whole input. Server VAD adds a turn to the conversation
        # before the bridge sees it committed, so the default context could include a turn still waiting for its reply.
        self.reply_context = []
        self.reply_in_flight = False
        self.interrupted = False  # applies to the one requested response, including before its ID arrives
        self.buffered_audio = {}  # PCM by item ID, held until the response shows whether it called stay_quiet
        # Reply audio as (item_id, pcm), played by its own task so that the API is read, and calls run, while
        # StackChan talks. An item_id of None ends the speech.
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
        # Generation can finish well before paced playback. Drop everything still waiting to be spoken, and take it
        # out of the reply context before the awaits below let a reply be requested: the user never heard it.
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
        """Play reply audio in order. finish_response holds back the end of speech while a tool follow-up is pending,
        so StackChan keeps speaking through a reply's calls into the reply to them."""
        while True:
            item_id, pcm = await self.audio.get()
            if item_id is None:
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
        """Run a response's calls together and add their results, in order, to the reply context.

        Movements and the photo take turns, in order, in the Toolbox, and an abort cancels the calls still running.
        Return False if an abort interrupted them."""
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
        """Request a reply to pending tool results, else to the oldest committed turn, unless the user is speaking
        or a response is in flight."""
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
        await self.api.send_json({"type": "response.create", "response": {
            "instructions": with_local_time(self.system, self.turn_time or self.device.local_now()),
            "input": [{"type": "item_reference", "id": item_id} for item_id in self.reply_context],
        }})

    async def finish_response(self, response):
        """Keep or delete a finished response's items, queue its audio and run its calls, then request what's next.

        stay_quiet drops the response's audio. As the only call in the response to a new turn, it also deletes that
        turn's input, so overheard speech leaves nothing in the conversation."""
        self.response_id = None
        if response["status"] == "failed":
            raise RuntimeError(f"Response failed: {response.get('status_details')}")
        audio, self.buffered_audio = self.buffered_audio, {}
        calls = [item for item in response["output"] if item["type"] == "function_call"]
        completed = response["status"] == "completed" and not self.interrupted
        quiet = any(call["name"] == "stay_quiet" for call in calls)
        # Only the response to a new turn has a turn_item, so a tool follow-up never dismisses what was said.
        dismiss = completed and quiet and len(calls) == 1 and self.turn_item is not None
        keep_audio = completed and not quiet
        run_calls = completed and not dismiss
        to_delete = [self.turn_item] if dismiss else []
        self.turn_item = None
        for item in response["output"]:
            if item["type"] == "message" and item.get("role") == "assistant":
                keep = keep_audio and item["id"] in audio  # the model remembers only what StackChan said aloud
            elif item["type"] == "function_call":
                keep = run_calls  # the output call_tools sends for a call refers to it
            else:
                continue
            if keep:
                self.reply_context.append(item["id"])
            else:
                to_delete.append(item["id"])
        if keep_audio:
            for item_id, pcm in audio.items():
                self.audio.put_nowait((item_id, pcm))
        tools_finished = await self.call_tools(calls) if run_calls and calls else False
        for item_id in to_delete:
            await self.delete_item(item_id)
        if not self.interrupted:
            # A response that spoke needs a follow-up only to answer what a lookup or photo returned.
            needs_reply = not audio or any(call["name"] in ANSWERED_TOOLS for call in calls)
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
                    pcm = self.buffered_audio.setdefault(event["item_id"], bytearray())
                    pcm.extend(base64.b64decode(event["delta"]))
            elif kind == "response.done":
                response = event["response"]
                if response["id"] == self.response_id:
                    await self.finish_response(response)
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
