"""Built-in and optional LangChain tools for the agent."""

from collections.abc import Awaitable, Callable, Collection
from typing import Any

from langchain_core.tools import BaseTool

from ..camera import CAMERA
from ..settings import Tools
from ._base import ToolContext, ToolEntry, tool_schema
from ._head import HEAD, NATIVE_GESTURES, HeadController, robot_result
from .camera import make_take_photo
from .express import make_express
from .head import make_turn_head
from .search import make_search_web
from .show import SHOW, dismiss_show, make_show
from .sleep import make_sleep
from .speak import speak
from .stay_quiet import stay_quiet


# Tools with fixed schemas. The expression schema depends on firmware capabilities.
REGISTRY: tuple[ToolEntry, ...] = (
    ToolEntry(make_sleep),
    ToolEntry(make_search_web, setting="search_web", needs_search=True),
    ToolEntry(make_turn_head, device_tool=HEAD),
    ToolEntry(make_take_photo, setting="take_photo", device_tool=CAMERA),
    ToolEntry(make_show, setting="show", device_tool=SHOW),
)

# What a fully equipped robot reports; the Admin preview has no connected robot to ask.
ALL_DEVICE_TOOLS: frozenset[str] = frozenset(
    entry.device_tool for entry in REGISTRY if entry.device_tool is not None
).union(NATIVE_GESTURES.values())


def _is_active(entry: ToolEntry, *, search_available: bool, device_tools: Collection[str], enabled: Tools) -> bool:
    if entry.setting is not None and not getattr(enabled, entry.setting):
        return False
    if entry.needs_search and not search_available:
        return False
    if entry.device_tool is not None and entry.device_tool not in device_tools:
        return False
    return True


def _build_tools(
    ctx: ToolContext, *, search_available: bool, device_tools: Collection[str], enabled: Tools,
) -> list[BaseTool]:
    tools = [make_express(ctx, device_tools=device_tools)]
    tools.extend(
        entry.factory(ctx)
        for entry in REGISTRY
        if _is_active(entry, search_available=search_available, device_tools=device_tools, enabled=enabled)
    )
    tools.extend((speak, stay_quiet))  # turn-taking is always available
    return tools


def tool_specs(*, device_tools: Collection[str], enabled: Tools) -> list[dict]:
    """OpenAI function schemas for the tools a robot reporting device_tools would be offered, without a session."""
    # Factories only read ctx when their tool is invoked, so schema export needs no live device.
    no_ctx: Any = None
    tools = _build_tools(no_ctx, search_available=True, device_tools=device_tools, enabled=enabled)
    return [tool_schema(t) for t in tools]


class Toolbox(ToolContext):
    """Per-session tool state and active LangChain tools for one connected robot."""

    def __init__(
        self,
        device: Any,
        search: Callable[[str], Awaitable[dict]] | None = None,
        enabled: Tools | None = None,
    ) -> None:
        super().__init__(device, search)
        self.enabled = enabled or Tools()

    def langchain_tools(self) -> list[BaseTool]:
        """Bind session tools according to settings and firmware capabilities."""
        return _build_tools(self, search_available=self.search is not None,
                            device_tools=self.device.tools, enabled=self.enabled)


__all__ = [
    "ALL_DEVICE_TOOLS",
    "HEAD",
    "SHOW",
    "dismiss_show",
    "HeadController",
    "NATIVE_GESTURES",
    "REGISTRY",
    "Toolbox",
    "tool_specs",
]
