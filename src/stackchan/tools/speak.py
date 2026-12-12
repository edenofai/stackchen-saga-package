"""Return the words StackChan should say on the Local backend."""

from typing import Annotated

from langchain_core.tools import tool
from pydantic import Field, StringConstraints

from ._base import ToolArgs


class SpeakArgs(ToolArgs):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(
        description="The exact words to say aloud.",
    )


@tool("speak", args_schema=SpeakArgs)
def speak(text: str) -> str:
    """
    Use this to say these words aloud as your reply
    to a direct address or a conversational follow-up.
    """
    return text
