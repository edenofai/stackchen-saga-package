"""Put StackChan to sleep: close the session after it says goodbye."""

from langchain_core.tools import BaseTool, tool

from ._base import NoArgs, ToolContext


def make_sleep(ctx: ToolContext) -> BaseTool:
    @tool("sleep", args_schema=NoArgs)
    async def sleep() -> dict:
        """
        Use this to enter sleep mode when the user
        says goodbye or asks you to shutdown or sleep.
        """
        ctx.device.goodbye = True
        ctx.device.note_activity()  # the goodbye may come in a follow-up reply
        return {"success": True, "message": "You are entering sleep mode."}

    return sleep
