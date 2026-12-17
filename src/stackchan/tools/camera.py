"""Camera tool: captures a photo from StackChan's camera without storing raw base64 in memory."""

import base64

from langchain_core.tools import BaseTool, tool

from ._base import NoArgs, ToolContext, handle_device_errors


def make_take_photo(ctx: ToolContext) -> BaseTool:
    @tool("take_photo", args_schema=NoArgs)
    @handle_device_errors
    async def take_photo() -> dict:
        """
        Use this to capture one new photo with your camera
        when needed to see or inspect objects in the room.
        """
        if ctx.photo_taken:  # begin_turn() clears this, so a turn takes at most one photo
            return {"error": "You are taking a photo right now. Please wait."}
        ctx.photo_taken = True
        ctx.latest_photo = None  # don't show a prior turn's photo if this capture fails
        async with ctx.head.lock:  # after the movements asked for before it; the firmware waits for them to stop
            jpeg = await ctx.device.camera.take_photo(ctx.device.rpc)
        ctx.latest_photo = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
        return {"success": True, "message": "You captured a new photo."}

    return take_photo
