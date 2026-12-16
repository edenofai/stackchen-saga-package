"""Provider endpoints shared by the agent, the model picker and Home."""

import asyncio
import os
import re
import time
from functools import cache
from importlib import import_module
from typing import NamedTuple

from aiohttp import ClientError, ClientSession


class Provider(NamedTuple):
    label: str
    url: str
    key_env: str


CLOUD = {
    "openai": Provider("ChatGPT", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "anthropic": Provider("Claude", "https://api.anthropic.com", "ANTHROPIC_API_KEY"),
    "gemini": Provider("Gemini", "https://generativelanguage.googleapis.com", "GEMINI_API_KEY"),
}
TIMEOUT = 5  # seconds to wait for the model list
LIST_TTL = {"local": 10, **dict.fromkeys(CLOUD, 60)}
GEMINI_API_VERSION = "v1beta"

_STANDARD_EFFORTS = ["low", "medium", "high"]
_EXTENDED_EFFORTS = [*_STANDARD_EFFORTS, "xhigh", "max"]
# The bundled profiles miss some levels and list unsupported options for some models.
_OPENAI_EFFORT_OVERRIDES = {
    "gpt-5-pro": [],  # fixed at high
    "gpt-5.2-pro": ["medium", "high", "xhigh"],
    "gpt-5.4-pro": ["medium", "high", "xhigh"],
    "gpt-5.5-pro": ["medium", "high", "xhigh"],
    "gpt-6.1-sol": _EXTENDED_EFFORTS,
    "gpt-6.1-terra": ["none", *_EXTENDED_EFFORTS],
    "gpt-6.3-astra": _EXTENDED_EFFORTS,
    **dict.fromkeys(("o1", "o3", "o3-mini", "o4-mini"), _STANDARD_EFFORTS),
}
_CLAUDE_ADAPTIVE_OPT_IN = {"claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8", "claude-sonnet-4-6"}
_GEMINI_BUDGET_MODEL = "gemini-2.5-flash-lite"
_GEMINI_BUDGETS = {"none": 0, "low": 1024, "medium": 4096, "high": 8192}
# The Gemini Developer API routes these legacy IDs to newer models.
_GEMINI_REDIRECTS = {"gemini-2.5-flash": "gemini-3.5-flash-lite", "gemini-2.5-pro": "gemini-3.8-flash"}


@cache
def _profiles(provider):
    # Read LangChain's bundled profiles without constructing a client for every model.
    package = "google_genai" if provider == "gemini" else provider
    try:
        return import_module(f"langchain_{package}.data._profiles")._PROFILES
    except (ImportError, AttributeError):
        # A package update can move the private registry. Leave effort at the model default.
        return {}


def reasoning_levels(provider, model):
    """Levels the picker can offer and the agent can safely send."""
    if provider == "openai":
        model = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model)
        if "-chat-" in model:
            return []
        if model in _OPENAI_EFFORT_OVERRIDES:
            return _OPENAI_EFFORT_OVERRIDES[model]
    elif provider == "anthropic" and model == "claude-haiku-5-5":
        return _EXTENDED_EFFORTS
    elif provider == "gemini":
        model = model.removeprefix("models/")
        if model == _GEMINI_BUDGET_MODEL:
            return list(_GEMINI_BUDGETS)
        model = _GEMINI_REDIRECTS.get(model, model)
        if model == "gemini-3.8-flash":
            return _STANDARD_EFFORTS
    return _profiles(provider).get(model, {}).get("reasoning_effort_levels", [])


def reasoning_choices(provider, models):
    return {model: levels for model in dict.fromkeys(models) if model and (levels := reasoning_levels(provider, model))}


def reasoning_params(config):
    provider, model = config.provider, config.model
    if provider == "local":
        return {} if config.reasoning == "not supported" else {"reasoning_effort": config.reasoning}
    effort = getattr(config, f"{provider}_reasoning")
    if effort == "default" or effort not in reasoning_levels(provider, model):
        return {}
    if provider == "anthropic":
        params = {"output_config": {"effort": effort}}
        if model in _CLAUDE_ADAPTIVE_OPT_IN:
            params["thinking"] = {"type": "adaptive", "display": "omitted"}
        return params
    if provider == "gemini" and model.removeprefix("models/") == _GEMINI_BUDGET_MODEL:
        return {"thinking_budget": _GEMINI_BUDGETS[effort]}
    return {"reasoning_effort": effort}


class ModelError(RuntimeError):
    """A connection or configuration problem safe to show in the console."""


def endpoint(provider, base_url):
    """Cloud keys only go to fixed provider endpoints, even for unsaved settings."""
    if provider == "local":
        return base_url.strip().rstrip("/"), os.environ.get("LLM_API_KEY") or "none"
    cloud = CLOUD.get(provider)
    if not cloud:
        raise ModelError("Unknown language model provider.")
    key = os.environ.get(cloud.key_env, "").strip()
    if not key:
        raise ModelError(f"Set {cloud.key_env} in .env and restart the bridge.")
    return cloud.url, key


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


def _gemini_chat(model):
    # Image and speech generators can advertise generateContent too.
    name = model["name"]
    return ("generateContent" in model.get("supportedGenerationMethods", [])
            and name.startswith("models/gemini-")
            and not re.search(r"-(audio|image|tts|live|robotics|computer-use|deep-research)", name))


async def _list_ids(http, provider, url, key):
    gemini = provider == "gemini"
    params = {}
    if gemini:
        url += f"/{GEMINI_API_VERSION}"
        headers = {"x-goog-api-key": key}
        params["pageSize"] = 1000
    else:
        headers = {"Authorization": f"Bearer {key}"}
        if provider == "anthropic":
            url += "/v1"
            headers["anthropic-version"] = "2026-10-21"
            params["limit"] = 1000

    ids = []
    seen = set()
    while True:
        async with http.get(f"{url}/models", headers=headers, params=params,
                            allow_redirects=provider == "local") as response:
            page = await response.json()
        models = page["models" if gemini else "data"]
        if not isinstance(models, list):
            raise ValueError("Invalid model list")
        if gemini:
            ids.extend(m["name"].removeprefix("models/") for m in models if _gemini_chat(m))
            cursor = page.get("nextPageToken")
            if cursor is None or cursor == "":
                return ids
        else:
            ids.extend(m["id"] for m in models)
            if provider != "anthropic" or not page.get("has_more"):
                return ids
            cursor = page["last_id"]
        if not isinstance(cursor, str) or not cursor.strip() or cursor in seen:
            raise ValueError("Invalid model list cursor")
        seen.add(cursor)
        params["pageToken" if gemini else "after_id"] = cursor


async def _fetch_models(provider, url, key):
    cloud = CLOUD.get(provider)
    try:
        async with asyncio.timeout(TIMEOUT), ClientSession(raise_for_status=True) as http:
            ids = await _list_ids(http, provider, url, key)
        if not all(isinstance(model, str) and model.strip() for model in ids):
            raise ValueError("Invalid model ID")
    except (ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as exc:
        if cloud:
            status = getattr(exc, "status", None)
            if status in (401, 403):
                raise ModelError(f"{cloud.label} denied access. Check {cloud.key_env} and its permissions.") from None
            if status == 400:
                hint = f" Check {cloud.key_env}." if provider == "gemini" else ""
                raise ModelError(f"{cloud.label} rejected the model list request (HTTP 400).{hint}") from None
            raise ModelError(f"Could not load {cloud.label} models. Check your connection and try again.") from None
        raise ModelError(f"No OpenAI-compatible server answers at {url}. Check the base URL, or start the server.") from None

    if provider == "openai":
        ids = sorted(model for model in ids if is_chat_model(model))
    if not ids:
        if cloud:
            raise ModelError(f"{cloud.label} listed no chat models for this API key.")
        raise ModelError("The local server listed no models. Load a model and try again.")
    return ids
