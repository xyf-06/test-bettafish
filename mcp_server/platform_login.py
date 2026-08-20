"""Platform-isolated login probing with serialized interactive sessions."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
from typing import Any, Mapping


_PUBLIC_STATES = frozenset(
    {"authenticated", "unauthenticated", "indeterminate", "verification_required"}
)


@dataclass(frozen=True)
class ProbeDecision:
    state: str
    attempts: int


class PlatformLoginCoordinator:
    def __init__(
        self,
        probes: Mapping[str, Any],
        *,
        indeterminate_retries: int = 2,
    ):
        self.probes = dict(probes)
        self.indeterminate_retries = max(0, int(indeterminate_retries))
        self._interactive_lock = Lock()

    def check(self, platform: str) -> str:
        return self.decide(platform, crawl_id="probe", interactive_allowed=False).state

    def decide(
        self,
        platform: str,
        crawl_id: str,
        interactive_allowed: bool,
    ) -> ProbeDecision:
        probe = self.probes.get(platform)
        if probe is None:
            return ProbeDecision("indeterminate", attempts=0)
        attempts = 0
        state = "indeterminate"
        for _ in range(self.indeterminate_retries + 1):
            attempts += 1
            try:
                state = str(probe.check(platform) or "indeterminate").strip().lower()
            except Exception:
                state = "indeterminate"
            if state not in _PUBLIC_STATES:
                state = "indeterminate"
            if state != "indeterminate":
                break
        if state == "unauthenticated" and interactive_allowed:
            state = "interactive"
        elif state == "indeterminate" and interactive_allowed:
            state = "browser_probe"
        return ProbeDecision(state, attempts=attempts)

    def run_interactive(self, platform: str, crawl_id: str, operation, *args, **kwargs):
        if not platform or not crawl_id:
            raise ValueError("platform and crawl_id are required for interactive login")
        with self._interactive_lock:
            return operation(*args, **kwargs)
