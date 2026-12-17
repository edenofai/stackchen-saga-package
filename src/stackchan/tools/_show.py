"""Track drawings that may still be visible on one robot."""

import asyncio
from time import monotonic


class ShowState:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()  # show requests take turns while dismissal can clear a pending request
        self._awaiting_ack = False
        self._expires_at: float | None = None

    def begin(self) -> None:
        self._awaiting_ack = True

    def settle(self, accepted: bool | None, duration: int) -> bool:
        """Record the expiry and return whether the request was still current."""
        if not self._awaiting_ack:
            return False
        self._awaiting_ack = False
        if accepted is False:
            return True

        expires_at = monotonic() + duration
        if accepted is None and self._expires_at is not None:
            # With a lost acknowledgement either drawing may still be visible.
            expires_at = max(self._expires_at, expires_at)
        self._expires_at = expires_at
        return True

    def clear(self) -> bool:
        """Forget the drawing and return whether to send a dismissal."""
        should_dismiss = self._awaiting_ack or (self._expires_at is not None and self._expires_at > monotonic())
        self._awaiting_ack = False
        self._expires_at = None
        return should_dismiss
