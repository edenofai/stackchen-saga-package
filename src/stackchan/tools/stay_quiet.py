"""Keep StackChan silent for this turn."""

from langchain_core.tools import tool

from ._base import NoArgs


@tool("stay_quiet", args_schema=NoArgs)
async def stay_quiet() -> dict:
    """Stay silent for this turn.
    Use this when the user is speaking to someone else or when a silent response fits.
    For a silent gesture, call this alongside the gesture tool in the same response.
    """

    return {
        "success": True,
        "message": "Your are staying silent.",
    }
