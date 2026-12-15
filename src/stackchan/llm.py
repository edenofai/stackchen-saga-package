"""The local agent's language model server: any server with an OpenAI-compatible API, such as LM Studio or Ollama.

Only aiohttp here, so the console can list models without loading LangChain."""

import os

from aiohttp import ClientError, ClientSession, ClientTimeout


# Keyless servers ignore this placeholder.
KEY = os.environ.get("LLM_API_KEY") or "none"
TIMEOUT = 3  # seconds to wait for the model list


async def models(base_url):
    """The ids of the models the server at base_url lists, or None if nothing OpenAI-compatible answers there."""
    try:
        async with ClientSession(timeout=ClientTimeout(total=TIMEOUT),
                                 headers={"Authorization": f"Bearer {KEY}"}) as http:
            async with http.get(f"{base_url.rstrip('/')}/models") as response:
                response.raise_for_status()
                return [model["id"] for model in (await response.json())["data"]]
    except (ClientError, TimeoutError, ValueError, KeyError, TypeError):
        return None
