import pytest

from mcp_server.error_codes import (
    PLATFORM_API_SOFT_BLOCK,
    PLATFORM_BUSINESS_EMPTY,
    PLATFORM_LOGIN_INDETERMINATE,
    PLATFORM_NETWORK_ERROR,
    PLATFORM_RATE_LIMITED,
    PLATFORM_SCHEMA_CHANGED,
    PLATFORM_UNAUTHENTICATED,
    PLATFORM_VERIFICATION_REQUIRED,
)
from mcp_server.platform_outcomes import FetchSource, FetchState, LoginState
from mcp_server.platform_status import aggregate_crawl_status, transition_platform_state


def test_report_state_catalog_is_complete():
    assert {state.value for state in LoginState} == {
        "authenticated",
        "unauthenticated",
        "indeterminate",
        "verification_required",
    }
    assert {state.value for state in FetchState} == {
        "queued",
        "running",
        "completed",
        "empty",
        "rate_limited",
        "verification_required",
        "failed",
        "timed_out",
    }
    assert {source.value for source in FetchSource} == {"api", "browser", "none"}


def test_report_error_catalog_is_complete():
    assert {
        PLATFORM_UNAUTHENTICATED,
        PLATFORM_LOGIN_INDETERMINATE,
        PLATFORM_VERIFICATION_REQUIRED,
        PLATFORM_BUSINESS_EMPTY,
        PLATFORM_API_SOFT_BLOCK,
        PLATFORM_SCHEMA_CHANGED,
        PLATFORM_RATE_LIMITED,
        PLATFORM_NETWORK_ERROR,
    } == {
        "PLATFORM_UNAUTHENTICATED",
        "PLATFORM_LOGIN_INDETERMINATE",
        "PLATFORM_VERIFICATION_REQUIRED",
        "PLATFORM_BUSINESS_EMPTY",
        "PLATFORM_API_SOFT_BLOCK",
        "PLATFORM_SCHEMA_CHANGED",
        "PLATFORM_RATE_LIMITED",
        "PLATFORM_NETWORK_ERROR",
    }


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("probing_login", "verification_required"),
        ("crawling", "verification_required"),
        ("crawling", "rate_limited"),
    ],
)
def test_explicit_platform_restrictions_are_terminal(current, target):
    assert transition_platform_state(current, target) == target


def test_platform_restriction_does_not_change_sibling_outcome():
    rows = [
        {"platform": "wb", "state": "completed", "accepted_count": 1},
        {"platform": "xhs", "state": "verification_required", "accepted_count": 0},
        {"platform": "dy", "state": "rate_limited", "accepted_count": 0},
    ]

    assert aggregate_crawl_status(rows) == "partial_success"
    assert [row["state"] for row in rows] == [
        "completed",
        "verification_required",
        "rate_limited",
    ]
