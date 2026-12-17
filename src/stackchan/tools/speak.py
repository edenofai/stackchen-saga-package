"""Return the words StackChan should say aloud."""

from typing import Annotated

from langchain_core.tools import tool
from pydantic import Field, StringConstraints

from ._base import ToolArgs


class SpeakArgs(ToolArgs):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(
        description="The exact words to speak. No emojis, directives or markup.",
    )


@tool("speak", args_schema=SpeakArgs)
def speak(text: str) -> str:
    """
    Use this to say these words aloud. 
    One or two sentences unless the user asks for more details.
    """
    return text
