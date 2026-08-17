"""MediaCrawler entrypoint with database settings supplied through the process environment."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Mapping


_ENVIRONMENT_FIELDS = {
    "MINDSPIDER_DB_HOST": "host",
    "MINDSPIDER_DB_USER": "user",
    "MINDSPIDER_DB_PASSWORD": "password",
    "MINDSPIDER_DB_NAME": "db_name",
    "MINDSPIDER_DB_PORT": "port",
}

_OUTCOME_FIELDS = frozenset(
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
_LOGIN_STATES = frozenset(
    {"authenticated", "unauthenticated", "indeterminate", "verification_required"}
)
_FETCH_STATES = frozenset(
    {"completed", "empty", "rate_limited", "verification_required", "failed"}
)
_FETCH_SOURCES = frozenset({"api", "browser", "none"})
_RESPONSE_CLASSES = frozenset(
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
_ERROR_CODES = _RESPONSE_CLASSES - {"success", "PLATFORM_BUSINESS_EMPTY"}
_PROBE_REASONS = frozenset(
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
    "success": ("authenticated", "completed", {"api", "browser"}, None, "completed"),
    "PLATFORM_BUSINESS_EMPTY": (
        "authenticated", "empty", {"browser"}, None, "api_browser_both_empty"
    ),
    "PLATFORM_UNAUTHENTICATED": (
        "unauthenticated", "failed", {"none"},
        "PLATFORM_UNAUTHENTICATED", "unauthenticated",
    ),
    "PLATFORM_LOGIN_INDETERMINATE": (
        "indeterminate", "failed", {"none"},
        "PLATFORM_LOGIN_INDETERMINATE", "login_indeterminate",
    ),
    "PLATFORM_VERIFICATION_REQUIRED": (
        "verification_required", "verification_required", {"browser"},
        "PLATFORM_VERIFICATION_REQUIRED", "verification_required",
    ),
    "PLATFORM_API_SOFT_BLOCK": (
        "authenticated", "failed", {"browser"},
        "PLATFORM_API_SOFT_BLOCK", "api_browser_disagreement",
    ),
    "PLATFORM_SCHEMA_CHANGED": (
        "authenticated", "failed", {"api"},
        "PLATFORM_SCHEMA_CHANGED", "schema_changed",
    ),
    "PLATFORM_RATE_LIMITED": (
        "authenticated", "rate_limited", {"api"},
        "PLATFORM_RATE_LIMITED", "rate_limited",
    ),
    "PLATFORM_NETWORK_ERROR": (
        "authenticated", "failed", {"browser"},
        "PLATFORM_NETWORK_ERROR", "network_error",
    ),
    "CRAWLER_PROCESS_FAILED": (
        "indeterminate", "failed", {"none"},
        "CRAWLER_PROCESS_FAILED", "crawler_failed",
    ),
}


def read_database_environment(environment: Mapping[str, str]) -> dict:
    result = {}
    for environment_name, field in _ENVIRONMENT_FIELDS.items():
        value = environment.get(environment_name)
        if value is None or str(value) == "":
            continue
        if field == "port":
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{environment_name} must be an integer") from exc
            if not 1 <= value <= 65535:
                raise ValueError(f"{environment_name} must be between 1 and 65535")
        result[field] = value
    return result


def apply_database_environment(overrides: dict) -> None:
    if not overrides:
        return
    from config import db_config

    db_config.mysql_db_config.update(overrides)
    db_config.postgresql_db_config.update(overrides)


def write_platform_outcome(path: Path, outcome: Mapping[str, object]) -> None:
    value = dict(outcome)
    if set(value) != _OUTCOME_FIELDS:
        raise ValueError("Platform outcome contains missing or unapproved fields")
    if value.get("version") != 1:
        raise ValueError("Unsupported platform outcome version")
    if value.get("login_state") not in _LOGIN_STATES:
        raise ValueError("Invalid platform login state")
    if value.get("fetch_state") not in _FETCH_STATES:
        raise ValueError("Invalid platform fetch state")
    if value.get("fetch_source") not in _FETCH_SOURCES:
        raise ValueError("Invalid platform fetch source")
    if value.get("response_class") not in _RESPONSE_CLASSES:
        raise ValueError("Invalid platform response class")
    if value.get("error_code") is not None and value.get("error_code") not in _ERROR_CODES:
        raise ValueError("Invalid platform error code")
    if value.get("probe_reason") not in _PROBE_REASONS:
        raise ValueError("Invalid platform probe reason")
    semantics = _OUTCOME_SEMANTICS.get(value["response_class"])
    if semantics is None:
        raise ValueError("Invalid platform outcome semantics")
    login_state, fetch_state, fetch_sources, error_code, probe_reason = semantics
    if (
        value["login_state"] != login_state
        or value["fetch_state"] != fetch_state
        or value["fetch_source"] not in fetch_sources
        or value["error_code"] != error_code
        or value["probe_reason"] != probe_reason
    ):
        raise ValueError("Inconsistent platform outcome semantics")

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=True, sort_keys=True), encoding="utf-8"
    )
    os.replace(temporary, destination)


def _successful_outcome(crawler) -> dict:
    response_class = str(getattr(crawler, "last_response_class", "success"))
    fetch_source = str(getattr(crawler, "last_fetch_source", "api"))
    fetched_item_count = max(0, int(getattr(crawler, "fetched_item_count", 0)))
    if fetched_item_count > 0:
        response_class = "success"
        fetch_source = "api"
        fetch_state = "completed"
        probe_reason = "completed"
    elif response_class == "PLATFORM_BUSINESS_EMPTY":
        fetch_state = "empty"
        probe_reason = "api_browser_both_empty"
    else:
        response_class = "success"
        fetch_state = "completed"
        probe_reason = "completed"
    return {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": fetch_state,
        "fetch_source": fetch_source if fetch_source in _FETCH_SOURCES else "api",
        "response_class": response_class,
        "error_code": None,
        "probe_reason": probe_reason,
    }


def _failed_outcome(error: BaseException) -> dict:
    error_name = type(error).__name__
    message = str(error).casefold()
    response_class = str(getattr(error, "response_class", ""))
    if error_name == "VerificationRequired" or "verification required" in message:
        login_state = "verification_required"
        fetch_state = "verification_required"
        fetch_source = "browser"
        response_class = "PLATFORM_VERIFICATION_REQUIRED"
        probe_reason = "verification_required"
    elif error_name == "ResponseSchemaChanged" or response_class == "PLATFORM_SCHEMA_CHANGED":
        login_state = "authenticated"
        fetch_state = "failed"
        fetch_source = "api"
        response_class = "PLATFORM_SCHEMA_CHANGED"
        probe_reason = "schema_changed"
    elif response_class == "PLATFORM_API_SOFT_BLOCK":
        login_state = "authenticated"
        fetch_state = "failed"
        fetch_source = "browser"
        probe_reason = "api_browser_disagreement"
    elif error_name == "IPBlockError" or "rate limit" in message:
        login_state = "authenticated"
        fetch_state = "rate_limited"
        fetch_source = "api"
        response_class = "PLATFORM_RATE_LIMITED"
        probe_reason = "rate_limited"
    elif "no authenticated session" in message:
        login_state = "unauthenticated"
        fetch_state = "failed"
        fetch_source = "none"
        response_class = "PLATFORM_UNAUTHENTICATED"
        probe_reason = "unauthenticated"
    elif "login state is indeterminate" in message:
        login_state = "indeterminate"
        fetch_state = "failed"
        fetch_source = "none"
        response_class = "PLATFORM_LOGIN_INDETERMINATE"
        probe_reason = "login_indeterminate"
    elif response_class == "PLATFORM_NETWORK_ERROR":
        login_state = "authenticated"
        fetch_state = "failed"
        fetch_source = "browser"
        probe_reason = "network_error"
    else:
        login_state = "indeterminate"
        fetch_state = "failed"
        fetch_source = "none"
        response_class = "CRAWLER_PROCESS_FAILED"
        probe_reason = "crawler_failed"
    return {
        "version": 1,
        "login_state": login_state,
        "fetch_state": fetch_state,
        "fetch_source": fetch_source,
        "response_class": response_class,
        "error_code": response_class,
        "probe_reason": probe_reason,
    }


def run() -> None:
    overrides = read_database_environment(os.environ)
    apply_database_environment(overrides)
    import main as crawler_main

    primary_error = None
    try:
        asyncio.get_event_loop().run_until_complete(crawler_main.main())
    except BaseException as exc:
        outcome = _failed_outcome(exc)
        primary_error = exc
    else:
        outcome = _successful_outcome(crawler_main.crawler)

    finalization_error = None
    outcome_path = os.getenv("MINDSPIDER_OUTCOME_PATH")
    if outcome_path and "outcome" in locals():
        try:
            write_platform_outcome(Path(outcome_path), outcome)
        except BaseException as exc:
            finalization_error = exc
    try:
        crawler_main.cleanup()
    except BaseException as exc:
        if finalization_error is None:
            finalization_error = exc
    if primary_error is not None:
        raise primary_error.with_traceback(primary_error.__traceback__)
    if finalization_error is not None:
        raise finalization_error


if __name__ == "__main__":
    run()
