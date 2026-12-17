"""Compile a drawing (with optional LVGL animations) on the bridge and send it to StackChan."""

import asyncio
from contextlib import suppress
from importlib.util import find_spec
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
        description=(
            "Lua, black 320×240, origin top left. Clipped x -320..639, y -240..479. "
            "≤64 shapes return handles. "
            "lv.rect(x,y,w,h,color), lv.circle(x,y,radius,color), lv.ring(x,y,radius,color,width), "
            "lv.line(x,y,x2,y2,color,width), lv.label(text,x,y,size,color). "
            "radius 1..160, color '#RRGGBB' (default '#FFC24A'), width 1..16 (2), size 16/20/24 (20). "
            "Text ≤96 bytes, printable ASCII plus ° and •. "
            "≤32 animations. lv.anim(handle,prop,from,to,ms,ease,mode,delay) defaults ease_in_out/once/0. "
            "prop names a numeric shape arg except size, e.g. 'radius'. "
            "lv.orbit(handle,cx,cy,r,from_deg,to_deg,ms,ease,mode,delay) defaults linear/loop/0. "
            "Moves x,y (line x2,y2) together, r 1..320, ±3600°, clockwise from right. "
            "ms 50..30000, delay 0..30000. Ease linear/ease_in/ease_out/ease_in_out/overshoot/bounce. "
            "Mode once/loop/pingpong. Per property latest start wins, then last call. "
            "math, string.{format,sub,upper,lower,len}, table.{insert,concat,unpack}, type, select."
        ),
    )
    duration: StrictInt = Field(default=10, ge=1, le=30, description="Seconds to display the drawing.")


async def compile_scene(code: str) -> str:
    """Keep Lua off the audio loop and discard the entire VM on abort or timeout."""
    source = code.encode()
    if len(source) > 8192:
        raise ValueError("Drawing source exceeds 8192 bytes")
    worker = Path(__file__).with_name("_draw.py")
    # Skip site initialization in each isolated process. Pass the installed
    # package directory so the worker can still find this environment's Lupa.
    lupa = find_spec("lupa")
    if not lupa or not lupa.origin:
        raise ValueError("Drawing failed")
    packages = Path(lupa.origin).parent.parent
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-S", str(worker), str(packages), env={}, cwd=worker.parent,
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
    @handle_device_errors
    async def draw(code: str, duration: int) -> dict:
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
            # Each compiled line is one shape or one anim or orbit animation.
            lines = scene.split("\n")
            animations = sum(line.startswith(("anim ", "orbit ")) for line in lines)
            logging.info("Showing a drawing for %d s: %d shape(s), %d animation(s)",
                         duration, len(lines) - animations, animations)
            return {"success": True, "message": "The drawing is on screen."}

    @tool("show", args_schema=ShowArgs)
    async def show(code: str, duration: int = 10) -> dict:
        """Use this to show graphics to the user."""
        result = await draw(code, duration)
        if "error" in result:
            logging.warning("show failed: %s", result["error"])
        return result

    return show
