"""The low-battery reminder, which Realtime voices outside any conversation."""

import base64

from aiohttp import ClientSession, WSMsgType

from ..audio import RATE
from ..battery import says_level, spell_level
from ..settings import settings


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


async def battery_speech(connect, instructions, facts, level):
    """Voice the low-battery reminder; return its (transcript, PCM)."""
    # A desk reminder can arrive without an open conversation, so it opens its own socket.
    async with ClientSession() as client, connect(client) as api:
        await api.send_json({"type": "response.create", "response": {
            "conversation": "none", "output_modalities": ["audio"],
            "instructions": spell_level(level, instructions),
            "input": [{"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": f"{facts}\nBattery: {level} percent."}]}],
            "audio": {"output": {"voice": settings.realtime.voice, "format": {"type": "audio/pcm", "rate": RATE}}},
        }})
        line, pcm = await read_reminder(api)
    if not says_level(level, line):
        raise ValueError(f"Realtime reminder did not open with the measured {level}% battery level")
    return line, pcm
