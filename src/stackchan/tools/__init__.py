"""LangChain tools for the agent, configured via settings.tools."""

from collections.abc import Awaitable, Callable, Collection
from typing import Any

from langchain_core.tools import BaseTool

from ..camera import CAMERA
from ..settings import Tools
from ._base import ToolContext, ToolEntry, tool_schema
from ._head import HEAD, NATIVE_GESTURES, HeadController
from .camera import make_take_photo
from .express import make_express
from .head import make_turn_head
from .search import make_search_web
from .sleep import make_sleep
from .speak import speak
from .stay_quiet import stay_quiet


# Tools with fixed schemas, each under its switch in settings.tools (turn_head's is "look"). The expression schema
# depends on both settings and firmware capabilities.
REGISTRY: tuple[ToolEntry, ...] = (
    ToolEntry("sleep", make_sleep),
    ToolEntry("search_web", make_search_web, needs_search=True),
    ToolEntry("look", make_turn_head, device_tool=HEAD),
    ToolEntry("take_photo", make_take_photo, device_tool=CAMERA),
)

# Tools whose results the model must still answer, even when it spoke before calling them.
ANSWERED_TOOLS: frozenset[str] = frozenset({"search_web", "take_photo"})

# What a fully equipped robot reports; the Admin preview has no connected robot to ask.
ALL_DEVICE_TOOLS: frozenset[str] = frozenset(
    entry.device_tool for entry in REGISTRY if entry.device_tool is not None
).union(NATIVE_GESTURES.values())


def _is_active(entry: ToolEntry, *, search: bool, device_tools: Collection[str], enabled: Tools) -> bool:
    if not getattr(enabled, entry.setting):
        return False
    if entry.needs_search and not search:
        return False
    if entry.device_tool is not None and entry.device_tool not in device_tools:
        return False
    return True


def _build_tools(
    ctx: ToolContext, *, search: bool, device_tools: Collection[str], enabled: Tools,
) -> list[BaseTool]:
    expression = make_express(ctx, device_tools=device_tools, enabled=enabled)
    tools = [expression] if expression is not None else []
    tools.extend(
        entry.factory(ctx)
        for entry in REGISTRY
        if _is_active(entry, search=search, device_tools=device_tools, enabled=enabled)
    )
    tools.extend((speak, stay_quiet))  # turn-taking is always available
    return tools


def tool_specs(*, device_tools: Collection[str], enabled: Tools) -> list[dict]:
    """OpenAI function schemas for the tools a robot reporting device_tools would be offered, without a session."""
    # Factories only read ctx when their tool is invoked, so schema export needs no live device.
    no_ctx: Any = None
    tools = _build_tools(no_ctx, search=enabled.search_web, device_tools=device_tools, enabled=enabled)
    return [tool_schema(t) for t in tools]


class Toolbox:
    """Binds enabled LangChain tools to one robot session."""

    def __init__(
        self,
        device: Any,
        search: Callable[[str], Awaitable[dict]] | None = None,
        enabled: Tools | None = None,
    ) -> None:
        self.ctx = ToolContext(device, search)
        self.enabled = enabled or Tools()

    def begin_turn(self) -> None:
        self.ctx.begin_turn()

    async def speaking(self) -> None:
        await self.ctx.speaking()

    def langchain_tools(self) -> list[BaseTool]:
        """Active LangChain tools for this session: enabled in settings and supported by the connected robot."""
        return _build_tools(self.ctx, search=self.ctx.search is not None,
                           device_tools=self.ctx.device.tools, enabled=self.enabled)


__all__ = [
    "ALL_DEVICE_TOOLS",
    "ANSWERED_TOOLS",
    "HEAD",
    "HeadController",
    "NATIVE_GESTURES",
    "REGISTRY",
    "Toolbox",
    "tool_specs",
]
