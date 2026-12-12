"""End the conversation after StackChan says goodbye."""

from langchain_core.tools import BaseTool, tool

from ._base import NoArgs, ToolContext


def make_end_conversation(ctx: ToolContext) -> BaseTool:
    @tool("end_conversation", args_schema=NoArgs)
    async def end_conversation() -> dict:
        """
        Use this to enter sleep mode when the user
        says goodbye or asks you to shutdown or sleep.
        """
        ctx.device.goodbye = True
        ctx.device.note_activity()  # the goodbye may come in a follow-up reply
        return {"success": True, "message": "You are entering sleep mode."}

    return end_conversation
