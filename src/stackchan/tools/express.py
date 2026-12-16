"""Independent face and gesture controls with choices matched to the robot."""

from collections.abc import Collection
from typing import Literal

from langchain_core.tools import BaseTool, tool
from pydantic import Field, create_model

from ._base import ToolArgs, ToolContext, handle_device_errors
from ._head import NATIVE_GESTURES


EMOTIONS = ("neutral", "happy", "angry", "sad", "tired", "doubtful")
FACE_MESSAGE = "Your expression is now {emotion}."
GESTURE_MESSAGES = {
    "nod": "You started nodding.",
    "shake_head": "You started shaking your head.",
}
GESTURE_GUIDANCE = {
    "nod": "Use 'nod' for agreement, acknowledgement or confirmation.",
    "shake_head": "Use 'shake_head' for disagreement, refusal or disbelief.",
}


def make_express(ctx: ToolContext, *, device_tools: Collection[str]) -> BaseTool:
    gestures = tuple(name for name, endpoint in NATIVE_GESTURES.items() if endpoint in device_tools)
    # Factories keep the internal defaults out of the model-facing schema.
    fields = {
        "emotion": (Literal[EMOTIONS], Field(default_factory=lambda: None, description="Face to display.")),
    }
    description = "Use this to express your emotion on your face."
    missing_action = "No action provided. Please specify 'emotion'."
    if gestures:
        guidance = " ".join(GESTURE_GUIDANCE[name] for name in gestures)
        fields["gesture"] = (Literal[gestures], Field(default_factory=lambda: None, description=guidance))
        description = ("Use this to express your emotion on your face, start a head movement, or do both. "
                       "Provide at least one action.")
        missing_action = "No action provided. Please specify at least one of 'emotion' or 'gesture'."

    args = create_model("ExpressArgs", __base__=ToolArgs, **fields)

    @tool("express", args_schema=args, description=description)
    async def express(emotion: str | None = None, gesture: str | None = None) -> dict:
        if emotion is None and gesture is None:
            return {"error": missing_action}

        face_result = {}

        async def send_face() -> None:
            ctx.looked_up = False  # the model's choice outlasts the lookup's face
            ctx.faces += 1
            await ctx.device.send("llm", emotion=emotion)
            face_result.update(sent=emotion, message=FACE_MESSAGE.format(emotion=emotion))

        @handle_device_errors
        async def perform() -> dict:
            if gesture is not None:
                before_start = send_face if emotion is not None else None
                return await ctx.head.gesture(gesture, before_start=before_start)
            await send_face()
            return {}

        result = await perform()
        if result.get("success"):
            result["message"] = f"{face_result.get('message', '')} {GESTURE_MESSAGES[gesture]}".lstrip()
        return {**face_result, **result}

    return express
