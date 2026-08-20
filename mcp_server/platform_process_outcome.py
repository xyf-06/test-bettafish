"""Validation for the redacted MediaCrawler child-process outcome protocol."""

from __future__ import annotations

from typing import Any, Mapping, Optional


OUTCOME_VERSION = 1
OUTCOME_FIELDS = frozenset(
    {
        "version",
        "login_state",
        "fetch_state",
        "fetch_source",
        "response_class",
        "error_code",
        "probe_reason",
    }
)
LOGIN_STATES = frozenset(
    {"authenticated", "unauthenticated", "indeterminate", "verification_required"}
)
FETCH_STATES = frozenset(
    {"completed", "empty", "rate_limited", "verification_required", "failed"}
)
FETCH_SOURCES = frozenset({"api", "browser", "none"})
RESPONSE_CLASSES = frozenset(
    {
        "success",
        "PLATFORM_UNAUTHENTICATED",
        "PLATFORM_LOGIN_INDETERMINATE",
        "PLATFORM_VERIFICATION_REQUIRED",
        "PLATFORM_BUSINESS_EMPTY",
        "PLATFORM_API_SOFT_BLOCK",
        "PLATFORM_SCHEMA_CHANGED",
        "PLATFORM_RATE_LIMITED",
        "PLATFORM_NETWORK_ERROR",
        "CRAWLER_PROCESS_FAILED",
    }
)
ERROR_CODES = RESPONSE_CLASSES - {"success", "PLATFORM_BUSINESS_EMPTY"}
PROBE_REASONS = frozenset(
    {
        "completed",
        "api_browser_both_empty",
        "api_browser_disagreement",
        "schema_changed",
        "verification_required",
        "rate_limited",
        "unauthenticated",
        "login_indeterminate",
        "network_error",
        "crawler_failed",
    }
)

_OUTCOME_SEMANTICS = {
    "success": {
        "login_state": "authenticated",
        "fetch_state": "completed",
        "fetch_sources": {"api", "browser"},
        "error_code": None,
        "probe_reason": "completed",
    },
    "PLATFORM_BUSINESS_EMPTY": {
        "login_state": "authenticated",
        "fetch_state": "empty",
        "fetch_sources": {"browser"},
        "error_code": None,
        "probe_reason": "api_browser_both_empty",
    },
    "PLATFORM_UNAUTHENTICATED": {
        "login_state": "unauthenticated",
        "fetch_state": "failed",
        "fetch_sources": {"none"},
        "error_code": "PLATFORM_UNAUTHENTICATED",
        "probe_reason": "unauthenticated",
    },
    "PLATFORM_LOGIN_INDETERMINATE": {
        "login_state": "indeterminate",
        "fetch_state": "failed",
        "fetch_sources": {"none"},
        "error_code": "PLATFORM_LOGIN_INDETERMINATE",
        "probe_reason": "login_indeterminate",
    },
    "PLATFORM_VERIFICATION_REQUIRED": {
        "login_state": "verification_required",
        "fetch_state": "verification_required",
        "fetch_sources": {"browser"},
        "error_code": "PLATFORM_VERIFICATION_REQUIRED",
        "probe_reason": "verification_required",
    },
    "PLATFORM_API_SOFT_BLOCK": {
        "login_state": "authenticated",
        "fetch_state": "failed",
        "fetch_sources": {"browser"},
        "error_code": "PLATFORM_API_SOFT_BLOCK",
        "probe_reason": "api_browser_disagreement",
    },
    "PLATFORM_SCHEMA_CHANGED": {
        "login_state": "authenticated",
        "fetch_state": "failed",
        "fetch_sources": {"api"},
        "error_code": "PLATFORM_SCHEMA_CHANGED",
        "probe_reason": "schema_changed",
    },
    "PLATFORM_RATE_LIMITED": {
        "login_state": "authenticated",
        "fetch_state": "rate_limited",
        "fetch_sources": {"api"},
        "error_code": "PLATFORM_RATE_LIMITED",
        "probe_reason": "rate_limited",
    },
    "PLATFORM_NETWORK_ERROR": {
        "login_state": "authenticated",
        "fetch_state": "failed",
        "fetch_sources": {"browser"},
        "error_code": "PLATFORM_NETWORK_ERROR",
        "probe_reason": "network_error",
    },
    "CRAWLER_PROCESS_FAILED": {
        "login_state": "indeterminate",
        "fetch_state": "failed",
        "fetch_sources": {"none"},
        "error_code": "CRAWLER_PROCESS_FAILED",
        "probe_reason": "crawler_failed",
    },
}


def validate_process_outcome(value: Any) -> Optional[dict[str, Any]]:
    if not isinstance(value, Mapping) or set(value) != OUTCOME_FIELDS:
        return None
    normalized = dict(value)
    if normalized.get("version") != OUTCOME_VERSION:
        return None
    if normalized.get("login_state") not in LOGIN_STATES:
        return None
    if normalized.get("fetch_state") not in FETCH_STATES:
        return None
    if normalized.get("fetch_source") not in FETCH_SOURCES:
        return None
    if normalized.get("response_class") not in RESPONSE_CLASSES:
        return None
    error_code = normalized.get("error_code")
    if error_code is not None and error_code not in ERROR_CODES:
        return None
    if normalized.get("probe_reason") not in PROBE_REASONS:
        return None
    semantics = _OUTCOME_SEMANTICS.get(normalized["response_class"])
    if semantics is None:
        return None
    for field in ("login_state", "fetch_state", "error_code", "probe_reason"):
        if normalized.get(field) != semantics[field]:
            return None
    if normalized.get("fetch_source") not in semantics["fetch_sources"]:
        return None
    return normalized
