"""Web search tool: looks up current public facts while showing a doubtful face."""

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from ._base import ToolArgs, ToolContext, handle_device_errors


class SearchArgs(ToolArgs):
    query: str = Field(description="A short, precise search query.")


def make_search_web(ctx: ToolContext) -> BaseTool:
    @tool("search_web", args_schema=SearchArgs)
    @handle_device_errors
    async def search_web(query: str) -> dict:
        """
        Use this tool before answering questions about current or changing public facts,
        such as news, forecasts, scores, or prices. Before searching, say a few words such as
        "Let me look that up". After searching, briefly answer and name the source aloud.
        If the lookup fails, state the reason and do not guess.
        """
        faces_before = ctx.faces
        await ctx.device.send("llm", emotion="doubtful")
        try:
            result = await ctx.search(query.strip())
            if "error" in result:
                return result
            return {**result, "message": "You searched the web."}
        finally:
            # Flag the face for ToolContext.speaking() to clear only now, so words queued before the lookup still
            # play under it. A face express() picked while the lookup ran takes precedence.
            if ctx.faces == faces_before:
                ctx.looked_up = True

    return search_web
