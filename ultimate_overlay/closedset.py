"""Widgets the user closed with their own X during the current showing of the overlay (pure bookkeeping)."""
from __future__ import annotations

from typing import Iterable


class ClosedSections:
    """Section ids closed for this showing only; the layout (enabled sections) is never touched."""

    def __init__(self) -> None:
        self._ids: set[str] = set()

    def add(self, sid: str) -> None:
        self._ids.add(sid)

    def clear(self) -> None:
        self._ids.clear()

    def __contains__(self, sid: object) -> bool:
        return sid in self._ids

    def __bool__(self) -> bool:
        return bool(self._ids)

    def to_show(self, enabled: Iterable[str]) -> list[str]:
        """The enabled sections that are still open, in the given order."""
        return [s for s in enabled if s not in self._ids]

    def all_closed(self, enabled: Iterable[str]) -> bool:
        """True when nothing is left to show (also for an empty enabled list)."""
        return not self.to_show(enabled)
