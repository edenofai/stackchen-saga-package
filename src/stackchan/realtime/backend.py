"""OpenAI Realtime backend: device audio streams straight to gpt-realtime over a WebSocket."""

import logging

from aiohttp import ClientSession, ClientTimeout

from ..audio import RATE
from ..settings import settings
from ..status import row
from ..tools import Toolbox
from . import reminder, search
from .conversation import Conversation


URL = "wss://api.openai.com/v1/realtime"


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
        return await reminder.battery_speech(self.connect, instructions, facts, level)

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

                toolbox = Toolbox(device, lookup if enabled.search_web else None, enabled=enabled)
                conversation = Conversation(device, api, toolbox, realtime.voice, self.prompts["personality"])
                await conversation.run()
