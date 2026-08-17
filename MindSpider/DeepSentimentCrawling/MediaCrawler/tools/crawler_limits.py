"""Helpers for enforcing caller-requested collection caps."""

from typing import Iterable, List, TypeVar


T = TypeVar("T")


def bounded_items(
    items: Iterable[T],
    requested_limit: int,
    already_kept: int = 0,
) -> List[T]:
    """Return only the remaining portion of a requested item cap."""
    remaining = max(0, int(requested_limit) - int(already_kept))
    return list(items)[:remaining]
