"""Keep StackChan silent for this turn."""

from langchain_core.tools import tool

from ._base import NoArgs


@tool("stay_quiet", args_schema=NoArgs)
async def stay_quiet() -> dict:
    """
    use this to stay silent.
    Either the words are not directed to you, 
    or a silent response fits better.
    """
    return {"success": True, "message": "You are staying silent."}
