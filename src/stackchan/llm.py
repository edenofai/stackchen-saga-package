"""Provider endpoints shared by the agent, the model picker and Home."""

import os
import re

from aiohttp import ClientError, ClientSession, ClientTimeout


OPENAI_URL = "https://api.openai.com/v1"
MISSING_OPENAI_KEY = "Set OPENAI_API_KEY in .env and restart the bridge."
TIMEOUT = 5  # seconds to wait for the model list


class ModelError(Exception):
    """A connection or configuration problem safe to show in the console."""


def endpoint(provider, base_url):
    """Only the fixed OpenAI endpoint gets the OpenAI key, even for unsaved settings."""
    if provider == "local":
        return base_url.rstrip("/"), os.environ.get("LLM_API_KEY") or "none"
    if provider != "openai":
        raise ModelError("Unknown language model provider.")
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise ModelError(MISSING_OPENAI_KEY)
    return OPENAI_URL, key


def is_chat_model(model: str) -> bool:
    # /models lists IDs without capabilities. Skip specialized GPT variants unsuitable for the agent.
    name = model.removeprefix("ft:").split(":", 1)[0]
    if not re.match(r"(gpt-\d|chatgpt-\d|o\d)", name):
        return False
    return not re.search(r"-(audio|codex|deep-research|image|instruct|realtime|search|transcribe|tts)", name)


async def models(provider, base_url):
    url, key = endpoint(provider, base_url)
    try:
        async with ClientSession(timeout=ClientTimeout(total=TIMEOUT)) as http:
            async with http.get(f"{url}/models", headers={"Authorization": f"Bearer {key}"}) as response:
                if provider == "openai" and response.status in (401, 403):
                    raise ModelError("OpenAI denied access. Check OPENAI_API_KEY and its permissions.")
                response.raise_for_status()
                ids = [model["id"] for model in (await response.json())["data"]]
                if not all(isinstance(model, str) for model in ids):
                    raise ValueError("Invalid model ID")
    except (ClientError, TimeoutError, ValueError, KeyError, TypeError):
        if provider == "openai":
            raise ModelError("Could not load OpenAI models. Check your connection and try again.") from None
        raise ModelError(f"No OpenAI-compatible server answers at {url}. Check the base URL, or start the server.") from None

    if provider == "openai":
        ids = sorted(model for model in ids if is_chat_model(model))
        if not ids:
            raise ModelError("OpenAI listed no chat models for this API key.")
    return ids
