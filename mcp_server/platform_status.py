"""Platform crawl state transitions and aggregate job status."""

from typing import Any, Iterable, Mapping


class InvalidStateTransition(ValueError):
    pass


TERMINAL_STATES = frozenset(
    {
        "completed",
        "empty",
        "rate_limited",
        "verification_required",
        "failed",
        "timed_out",
        "cancelled",
    }
)

_TRANSITIONS = {
    "queued": {"probing_login", "cancelled"},
    "probing_login": {
        "authenticated",
        "waiting_login",
        "rate_limited",
        "verification_required",
        "retrying",
        "failed",
        "cancelled",
    },
    "waiting_login": {
        "authenticated",
        "rate_limited",
        "verification_required",
        "timed_out",
        "failed",
        "cancelled",
    },
    "authenticated": {"crawling", "cancelled"},
    "crawling": {
        "verifying",
        "rate_limited",
        "verification_required",
        "retrying",
        "timed_out",
        "failed",
        "cancelled",
    },
    "verifying": {"completed", "empty", "failed", "cancelled"},
    "retrying": {"probing_login", "crawling", "failed", "cancelled"},
    "stale": {"retrying", "failed", "cancelled"},
}


def transition_platform_state(current: str, target: str) -> str:
    current = str(current or "")
    target = str(target or "")
    if current == target:
        return current
    if target not in _TRANSITIONS.get(current, set()):
        raise InvalidStateTransition(f"Invalid platform state transition: {current} -> {target}")
    return target


def aggregate_crawl_status(platform_rows: Iterable[Mapping[str, Any]]) -> str:
    rows = list(platform_rows or ())
    if not rows:
        return "queued"

    states = {str(row.get("state") or "queued") for row in rows}
    accepted = sum(max(0, int(row.get("accepted_count") or 0)) for row in rows)
    if not states.issubset(TERMINAL_STATES):
        return "running" if states != {"queued"} else "queued"
    if states == {"cancelled"}:
        return "cancelled"
    if accepted > 0:
        return "completed" if states == {"completed"} else "partial_success"
    if states.issubset({"completed", "empty"}):
        return "empty"
    return "failed"

