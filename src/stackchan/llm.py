"""Provider endpoints shared by the agent, the model picker and Home."""

import asyncio
import os
import re
import time

from aiohttp import ClientError, ClientSession, ClientTimeout


OPENAI_URL = "https://api.openai.com/v1"
TIMEOUT = 5  # seconds to wait for the model list
LIST_TTL = {"local": 10, "openai": 60}  # Local servers can load and unload models frequently.


class ModelError(RuntimeError):
    """A connection or configuration problem safe to show in the console."""


def endpoint(provider, base_url):
    """Only the fixed OpenAI endpoint gets the OpenAI key, even for unsaved settings."""
    if provider == "local":
        return base_url.strip().rstrip("/"), os.environ.get("LLM_API_KEY") or "none"
    if provider != "openai":
        raise ModelError("Unknown language model provider.")
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise ModelError("Set OPENAI_API_KEY in .env and restart the bridge.")
    return OPENAI_URL, key


def is_chat_model(model: str) -> bool:
    # /models lists IDs without capabilities. Skip specialized GPT variants unsuitable for the agent.
    name = model.removeprefix("ft:").split(":", 1)[0]
    if not re.match(r"(gpt-\d|chatgpt-\d|o\d)", name):
        return False
    return not re.search(r"-(audio|codex|deep-research|image|instruct|realtime|search|transcribe|tts)", name)


class _ModelList:
    def __init__(self, source):
        self.source = source
        self.lock = asyncio.Lock()
        self.expires = 0
        self.ids = []


class ModelCatalog:
    """Home and Settings share one recent successful list per provider."""

    def __init__(self):
        self._cache = {}

    async def list(self, provider, base_url):
        source = endpoint(provider, base_url)
        entry = self._cache.get(provider)
        if entry is None or entry.source != source:
            # A new URL must not wait for a slow request to the old one.
            entry = self._cache[provider] = _ModelList(source)
        async with entry.lock:
            if time.monotonic() >= entry.expires:
                entry.ids = await _fetch_models(provider, *source)
                entry.expires = time.monotonic() + LIST_TTL[provider]
            return entry.ids


async def _fetch_models(provider, url, key):
    try:
        async with ClientSession(timeout=ClientTimeout(total=TIMEOUT)) as http:
            async with http.get(f"{url}/models", headers={"Authorization": f"Bearer {key}"}) as response:
                if provider == "openai" and response.status in (401, 403):
                    raise ModelError("OpenAI denied access. Check OPENAI_API_KEY and its permissions.")
                response.raise_for_status()
                data = (await response.json())["data"]
                if not isinstance(data, list):
                    raise ValueError("Invalid model list")
                ids = [model["id"] for model in data]
                if not all(isinstance(model, str) and model.strip() for model in ids):
                    raise ValueError("Invalid model ID")
    except (ClientError, TimeoutError, ValueError, KeyError, TypeError):
        if provider == "openai":
            raise ModelError("Could not load OpenAI models. Check your connection and try again.") from None
        raise ModelError(f"No OpenAI-compatible server answers at {url}. Check the base URL, or start the server.") from None

    if provider == "openai":
        ids = sorted(model for model in ids if is_chat_model(model))
        if not ids:
            raise ModelError("OpenAI listed no chat models for this API key.")
    elif not ids:
        raise ModelError("The local server listed no models. Load a model and try again.")
    return ids
