"""Shared head/servo controller: serializes head turns, gestures, and camera captures."""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable


HEAD = "self.robot.set_head_angles"
NATIVE_GESTURES = {"nod": "self.robot.nod", "shake_head": "self.robot.shake_head"}
YAW, PITCH = (-128, 128), (5, 85)  # head limits in degrees


def robot_result(tool: str, result: dict) -> dict:
    """A firmware tool's MCP result. A reported error raises ValueError with the robot's words, which
    handle_device_errors returns as {"error": ...} like any other tool failure."""
    if result.get("isError"):
        words = " ".join(block.get("text", "") for block in result.get("content", []))
        raise ValueError(words or f"{tool} reported an error")
    return result


class HeadController:
    """Coordinates head turns and native firmware gestures against one device."""

    # set_head_angles returns as soon as the servos start. At this speed the firmware's critically damped
    # spring brings even a 90° turn within about 2° of its target in HEAD_SETTLE seconds.
    HEAD_SPEED, HEAD_SETTLE = 150, 1.2
    GESTURE_POLL, GESTURE_TIMEOUT = 0.1, 6.0  # seconds between status reads and maximum time per gesture
    GESTURE_SETTLE = 0.2  # "done" can arrive with the servo still easing its last 2° into place

    def __init__(self, device) -> None:
        self.device = device
        self.lock = asyncio.Lock()  # movements and photos take turns, in the order the model asked for them
        self.still_at = 0.0  # event loop time when the last head turn has settled, for the next to wait for
        self.gestures: set[asyncio.Task] = set()  # tasks holding the head until a started gesture ends

    async def _settle(self) -> None:
        """Wait out the last movement: the firmware would retarget a look that is still moving, or stop it short
        to start a gesture. Call with the lock held."""
        settling = self.still_at - asyncio.get_running_loop().time()
        if settling > 0:
            await asyncio.sleep(settling)

    async def look(self, yaw: int, pitch: int) -> dict:
        """Turn the head once the movements asked for before it have finished and settled."""
        async with self.lock:
            await self._settle()
            try:
                return robot_result(HEAD, await self.device.rpc("tools/call", {"name": HEAD, "arguments": {
                    "yaw": yaw, "pitch": pitch, "speed": self.HEAD_SPEED}}))
            finally:  # a timed-out or interrupted command may also have started moving the head
                self.still_at = asyncio.get_running_loop().time() + self.HEAD_SETTLE

    async def gesture(self, name: str, *, before_start: Callable[[], Awaitable[None]] | None = None) -> dict:
        """Start a gesture once the movements asked for before it have finished and settled."""
        await self.lock.acquire()
        watching = False  # a started gesture keeps the lock until it ends
        try:
            await self._settle()
            # Reserve the head before sending the paired face so later actions cannot overtake this gesture.
            if before_start is not None:
                await before_start()
            result, watching = await self._start_gesture(NATIVE_GESTURES[name])
            return result
        finally:
            if not watching:
                self.lock.release()

    async def _start_gesture(self, tool: str) -> tuple[dict, bool]:
        """Start a gesture; return (result, watching). The reply goes on once the robot confirms the start, so
        StackChan talks while its head moves, and a task keeps the head until the gesture ends."""
        # A caller-owned ID lets us stop this gesture, on a timeout or cancellation, even if its start
        # acknowledgement was lost.
        request_id = secrets.randbelow(2**31 - 1) + 1
        deadline = asyncio.get_running_loop().time() + self.GESTURE_TIMEOUT
        state = None
        try:
            async with asyncio.timeout_at(deadline):
                state = (await self.device.call_tool(tool, id=request_id))["state"]
        finally:
            if state != "running":
                await self._end_gesture(tool, request_id, state)
        if state != "running":
            return {"success": True} if state == "done" else {"error": f"Device gesture reported {state}"}, False
        watcher = asyncio.create_task(self._watch_gesture(tool, request_id, deadline))
        self.gestures.add(watcher)  # asyncio keeps only a weak reference to a task
        watcher.add_done_callback(self.gestures.discard)
        return {"success": True}, True

    async def _watch_gesture(self, tool: str, request_id: int, deadline: float) -> None:
        """Hold the head until a started gesture ends, so the next movement waits for it."""
        state = "running"
        try:
            async with asyncio.timeout_at(deadline):
                while state == "running":
                    await asyncio.sleep(self.GESTURE_POLL)
                    state = (await self.device.call_tool(tool, id=request_id, action="status"))["state"]
            if state != "done":
                logging.warning("%s ended early: %s", tool, state)
        except Exception as exc:  # nothing awaits this task, so say here what ended it
            logging.warning("Stopping %s: %r", tool, exc)
        finally:
            await self._end_gesture(tool, request_id, state)
            self.lock.release()

    async def _end_gesture(self, tool: str, request_id: int, state: str | None) -> None:
        """Let the head settle after a gesture, first stopping it on the robot if it may still be running."""
        settle = self.GESTURE_SETTLE if state == "done" else self.HEAD_SETTLE
        self.still_at = asyncio.get_running_loop().time() + settle
        if state in (None, "running"):
            try:
                await self.device.rpc("tools/call", {"name": tool, "arguments": {"id": request_id, "action": "cancel"}},
                                      wait_for_reply=False)
            except (OSError, RuntimeError) as exc:
                logging.debug("Could not deliver gesture cancellation: %r", exc)
