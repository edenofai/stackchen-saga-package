"""Shared tool context, schema helpers, and uniform device error handling."""

import asyncio
import functools
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_function
from pydantic import BaseModel, ConfigDict

from ._head import HeadController


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(ToolArgs):
    pass


class ToolContext:
    """Per-session state shared across all tools bound to one connected robot."""

    def __init__(self, device: Any, search: Callable[[str], Awaitable[dict]] | None = None) -> None:
        self.device = device
        self.search = search
        self.head = HeadController(device)
        self.show_lock = asyncio.Lock()
        self.showing = False  # may still be on screen until the device timer expires
        self.photo_taken = False
        self.latest_photo: str | None = None  # JPEG data URL kept out of serialized chat history
        self.looked_up = False  # a lookup has returned, and its doubtful face waits for the answer to start
        self.faces = 0  # faces the model has picked, so a lookup can tell if one was picked while it ran

    def begin_turn(self) -> None:
        """Reset per-turn tool guards at the start of a new user turn."""
        self.photo_taken = False

    async def speaking(self) -> None:
        """Call before playing reply audio: the answer to a lookup clears its doubtful face."""
        if self.looked_up:
            self.looked_up = False
            await self.device.send("llm", emotion="neutral")


@dataclass(frozen=True)
class ToolEntry:
    """Static registry entry linking a tool factory to its setting and availability requirements."""

    factory: Callable[[ToolContext], BaseTool]
    setting: str | None = None  # field name on settings.Tools, if optional
    device_tool: str | None = None
    needs_search: bool = False


def handle_device_errors(fn: Callable[..., Awaitable[dict]]) -> Callable[..., Awaitable[dict]]:
    """Translate expected device timeouts and malformed responses into structured error dicts.

    asyncio.CancelledError propagates so aborts still unwind cleanly.
    """
    @functools.wraps(fn)
    async def wrapped(*args: Any, **kwargs: Any) -> dict:
        try:
            return await fn(*args, **kwargs)
        except TimeoutError:
            return {"error": "Your body did not acknowledge the requested action in time"}
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            logging.debug("Tool %s failed: %r", fn.__name__, exc)
            return {"error": str(exc)}

    return wrapped


def tool_schema(t: BaseTool) -> dict:
    """Export a LangChain tool in the shape the Admin preview displays."""
    spec = convert_to_openai_function(t)
    params = dict(spec.get("parameters", {"type": "object", "properties": {}}))
    params.setdefault("properties", {})
    return {"name": spec["name"], "description": spec["description"], "parameters": params}
