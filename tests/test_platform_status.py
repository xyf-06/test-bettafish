import pytest

from mcp_server.platform_status import (
    InvalidStateTransition,
    aggregate_crawl_status,
    transition_platform_state,
)


def test_platform_state_rejects_terminal_state_regression():
    with pytest.raises(InvalidStateTransition):
        transition_platform_state("completed", "crawling")


def test_platform_state_accepts_expected_execution_path():
    state = "queued"
    for target in ("probing_login", "authenticated", "crawling", "verifying", "completed"):
        state = transition_platform_state(state, target)

    assert state == "completed"


def test_waiting_login_can_fail_when_interactive_browser_process_fails():
    assert transition_platform_state("waiting_login", "failed") == "failed"


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (
            [
                {"state": "completed", "accepted_count": 3},
                {"state": "completed", "accepted_count": 1},
            ],
            "completed",
        ),
        (
            [
                {"state": "completed", "accepted_count": 3},
                {"state": "failed", "accepted_count": 0},
            ],
            "partial_success",
        ),
        (
            [
                {"state": "empty", "accepted_count": 0},
                {"state": "completed", "accepted_count": 0},
            ],
            "empty",
        ),
        (
            [
                {"state": "failed", "accepted_count": 0},
                {"state": "timed_out", "accepted_count": 0},
            ],
            "failed",
        ),
        (
            [
                {"state": "crawling", "accepted_count": 1},
                {"state": "queued", "accepted_count": 0},
            ],
            "running",
        ),
    ],
)
def test_aggregate_crawl_status(rows, expected):
    assert aggregate_crawl_status(rows) == expected

