"""Compile a drawing (with optional LVGL animations) on the bridge and send it to StackChan."""

import asyncio
from contextlib import suppress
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
        description="Lua for a black 320×240 screen (0,0 at top left). "
                    "Coordinates, including line endpoints, can extend off screen (x -320..639, y -240..479). "
                    "Off-screen portions are clipped. Up to 64 shapes (each returns a handle): "
                    "lv.rect(x,y,w,h,color), lv.circle(x,y,radius,color), lv.ring(x,y,radius,color,width), "
                    "lv.line(x,y,x2,y2,color,width), lv.label(text,x,y,size,color). "
                    "Optional: color '#RRGGBB' (default '#FFC24A'), width 1–16 (2), label size 16, 20 or 24 (20). "
                    "Up to 32 native animations (ms 50–30000, delay 0–30000): "
                    "lv.anim(shape,prop,from,to,ms,ease,mode,delay) animates x, y, w/h (rect), radius (circle/ring), "
                    "width (ring/line), or x2/y2 (line); defaults ease='ease_in_out', mode='once', delay=0. "
                    "lv.orbit(shape,cx,cy,r,from_deg,to_deg,ms,ease,mode,delay) orbits x,y (or line x2,y2) around cx,cy "
                    "(r 1–320, deg -3600..3600, 0°=right, clockwise); defaults ease='linear', mode='loop', delay=0. "
                    "Easing: linear, ease_in, ease_out, ease_in_out, overshoot, bounce. Mode: once, loop, pingpong. "
                    "When animations share a property, a later start replaces the earlier animation. "
                    "For equal delays the last declaration wins. An orbit controls both coordinates together. "
                    "Use radii 1–160 and single-line labels (≤96 UTF-8 bytes) with printable ASCII, ° or •. "
                    "Includes math, string.format, string.sub, string.upper, string.lower, string.len, "
                    "table.insert, table.concat, table.unpack, type and select.",
    )
    duration: StrictInt = Field(default=10, ge=1, le=30, description="Seconds to display the drawing.")


async def compile_scene(code: str) -> str:
    """Keep Lua off the audio loop and discard the entire VM on abort or timeout."""
    source = code.encode()
    if len(source) > 8192:
        raise ValueError("Drawing source exceeds 8192 bytes")
    worker = Path(__file__).with_name("_draw.py")
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(worker), env={}, cwd=worker.parent,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        logging.debug("Could not start drawing compiler: %r", exc)
        raise ValueError("Could not start the drawing compiler") from exc
    try:
        async with asyncio.timeout(2):
            output, error = await proc.communicate(source)
    except TimeoutError:
        raise ValueError("Drawing took too long") from None
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    if proc.returncode or not 0 < len(output) <= 4096:
        if proc.returncode == 65:  # EX_DATAERR from _draw.py
            detail = error.decode(errors="replace").strip().splitlines()
            if detail:
                raise ValueError(detail[0][:200])
        raise ValueError("Drawing failed")
    return output.decode()


async def dismiss_show(ctx: ToolContext) -> None:
    """The event reader handles aborts itself, so it cannot wait for an RPC reply."""
    if not ctx.show_state.clear():
        return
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
        state = ctx.show_state
        async with state.lock:
            scene = await compile_scene(code)
            if ctx.device.sleep:
                return {"error": "The screen is going to sleep"}
            state.begin()
            accepted = None
            try:
                accepted = await ctx.device.call_tool(SHOW, scene=scene, duration=duration) is True
            finally:
                still_current = state.settle(accepted, duration)
            if not accepted:
                return {"error": "The screen rejected the drawing"}
            if not still_current:
                return {"error": "The drawing was dismissed"}
            return {"success": True, "message": "The drawing is on screen."}

    return show
