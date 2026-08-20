import threading

from mcp_server.platform_login import PlatformLoginCoordinator, ProbeDecision


class SequenceProbe:
    def __init__(self, states):
        self.states = list(states)
        self.calls = 0

    def check(self, platform):
        self.calls += 1
        return self.states.pop(0)


def test_indeterminate_probe_retries_within_budget_without_becoming_logged_out():
    probe = SequenceProbe(["indeterminate", "indeterminate", "authenticated"])
    coordinator = PlatformLoginCoordinator({"wb": probe}, indeterminate_retries=2)

    decision = coordinator.decide("wb", crawl_id="crawl-1", interactive_allowed=True)

    assert decision == ProbeDecision("authenticated", attempts=3)
    assert probe.calls == 3


def test_explicit_logout_enters_interactive_path_only_when_allowed():
    coordinator = PlatformLoginCoordinator(
        {"wb": SequenceProbe(["unauthenticated", "unauthenticated"])}
    )

    assert coordinator.decide("wb", "crawl-1", interactive_allowed=True).state == "interactive"
    assert coordinator.decide("wb", "crawl-2", interactive_allowed=False).state == "unauthenticated"


def test_interactive_logins_are_serialized():
    coordinator = PlatformLoginCoordinator({})
    active = 0
    maximum = 0
    lock = threading.Lock()
    first_entered = threading.Event()
    release = threading.Event()

    def operation(name):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
            first_entered.set()
        release.wait(timeout=2)
        with lock:
            active -= 1
        return name

    results = []
    first = threading.Thread(
        target=lambda: results.append(coordinator.run_interactive("wb", "crawl-1", operation, "wb"))
    )
    second = threading.Thread(
        target=lambda: results.append(
            coordinator.run_interactive("zhihu", "crawl-2", operation, "zhihu")
        )
    )
    first.start()
    first_entered.wait(timeout=1)
    second.start()
    release.set()
    first.join(timeout=2)
    second.join(timeout=2)

    assert sorted(results) == ["wb", "zhihu"]
    assert maximum == 1


def test_unknown_platform_has_indeterminate_decision():
    coordinator = PlatformLoginCoordinator({})

    assert coordinator.decide("dy", "crawl-1", interactive_allowed=True) == ProbeDecision(
        "indeterminate", attempts=0
    )


def test_indeterminate_probe_delegates_to_browser_only_when_explicitly_allowed():
    allowed = PlatformLoginCoordinator(
        {"wb": SequenceProbe(["indeterminate", "indeterminate", "indeterminate"])},
        indeterminate_retries=2,
    )
    denied = PlatformLoginCoordinator(
        {"wb": SequenceProbe(["indeterminate", "indeterminate", "indeterminate"])},
        indeterminate_retries=2,
    )

    assert allowed.decide("wb", "crawl-1", interactive_allowed=True) == ProbeDecision(
        "browser_probe", attempts=3
    )
    assert denied.decide("wb", "crawl-2", interactive_allowed=False) == ProbeDecision(
        "indeterminate", attempts=3
    )
