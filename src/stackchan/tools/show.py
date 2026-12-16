"""Compile a single static drawing on the bridge and send it to StackChan."""

import asyncio
import logging
from pathlib import Path
import sys

from langchain_core.tools import BaseTool, tool
from pydantic import Field, StrictInt

from ._base import ToolArgs, ToolContext, handle_device_errors


SHOW = "self.screen.show"


class ShowArgs(ToolArgs):
    code: str = Field(
        min_length=1, max_length=8192,
        description="Lua for a 320×240 screen. Use lv.rect(x,y,w,h), lv.circle(x,y,r), lv.ring(x,y,r), "
                    "lv.line(x,y,x2,y2) or lv.label(text,x,y).",
    )
    duration: StrictInt = Field(default=10, ge=1, le=30, description="Seconds to display the drawing.")


async def compile_scene(code: str) -> str:
    """Keep Lua off the audio loop and discard the entire VM on abort or timeout."""
    source = code.encode()
    if len(source) > 8192:
        raise ValueError("Drawing source exceeds 8192 bytes")
    worker = Path(__file__).with_name("_draw.py")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", str(worker), env={}, cwd=worker.parent,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(2):
            output, error = await proc.communicate(source)
    except TimeoutError:
        raise ValueError("Drawing took too long") from None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or not 0 < len(output) <= 4096:
        detail = error.decode(errors="replace").strip().splitlines()
        raise ValueError(detail[0][:200] if detail and proc.returncode == 1 else "Drawing failed")
    return output.decode()


async def dismiss_show(ctx: ToolContext) -> None:
    """The event reader handles aborts itself, so it cannot wait for an RPC reply."""
    if ctx.showing:
        ctx.showing = False
        try:
            await ctx.device.rpc("tools/call", {"name": SHOW, "arguments": {"scene": "", "duration": 0}},
                                 wait_for_reply=False)
        except (OSError, RuntimeError) as exc:
            logging.debug("Could not dismiss drawing: %r", exc)


def make_show(ctx: ToolContext) -> BaseTool:
    @tool("show", args_schema=ShowArgs)
    @handle_device_errors
    async def show(code: str, duration: int = 10) -> dict:
        """Use this to show graphics to the user."""
        async with ctx.show_lock:
            scene = await compile_scene(code)
            if ctx.device.sleep:
                return {"error": "The screen is going to sleep"}
            ctx.showing = True
            if await ctx.device.call_tool(SHOW, scene=scene, duration=duration) is not True:
                return {"error": "The screen rejected the drawing"}
            return {"success": True, "message": "The drawing is on screen."}

    return show
