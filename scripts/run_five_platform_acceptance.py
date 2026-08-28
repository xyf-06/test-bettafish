"""Run one bounded, redacted five-platform structured-crawl acceptance check."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


PLATFORMS = ("wb", "zhihu", "bili", "xhs", "dy")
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
COUNT_FIELDS = (
    "matched_count",
    "fetched_count",
    "persisted_count",
    "linked_count",
    "accepted_count",
    "rejected_count",
    "duplicate_count",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _reference(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _terminal(snapshot: dict) -> bool:
    rows = list(snapshot.get("platforms") or ())
    return bool(rows) and all(str(row.get("state")) in TERMINAL_STATES for row in rows)


def _classification(row: dict, *, passed: bool, deadline_expired: bool) -> str:
    state = str(row.get("state") or "")
    login_state = str(row.get("login_state") or "")
    error_code = str(row.get("error_code") or row.get("response_class") or "")
    if passed:
        return "pass"
    if deadline_expired and state not in TERMINAL_STATES:
        return "timed_out"
    if state == "empty" or error_code == "PLATFORM_BUSINESS_EMPTY":
        return "empty"
    if (
        state == "verification_required"
        or login_state == "verification_required"
        or error_code == "PLATFORM_VERIFICATION_REQUIRED"
    ):
        return "verification_required"
    if login_state == "unauthenticated" or error_code == "PLATFORM_UNAUTHENTICATED":
        return "unauthenticated"
    if state == "rate_limited" or error_code == "PLATFORM_RATE_LIMITED":
        return "rate_limited"
    if error_code == "PLATFORM_SCHEMA_CHANGED":
        return "schema_changed"
    if state == "timed_out":
        return "timed_out"
    return "failed"


def _platform_result(
    service: Any,
    snapshot: dict,
    row: dict,
    *,
    deadline_expired: bool = False,
) -> dict:
    platform = str(row.get("platform") or "")
    response = service.query_crawl_evidence(
        {
            "crawl_id": snapshot["crawl_id"],
            "platform": platform,
            "accepted": True,
            "limit": 2,
        }
    )
    evidence = list(response.get("items") or ())
    owned = [
        item
        for item in evidence
        if item.get("crawl_id") == snapshot.get("crawl_id")
        and item.get("contract_id") == snapshot.get("contract_id")
        and item.get("platform") == platform
        and item.get("accepted") is True
        and item.get("database_verified") is True
    ]
    persisted = max(0, int(row.get("persisted_count") or 0))
    result = {
        "platform": platform,
        "state": row.get("state"),
        "login_state": row.get("login_state"),
        "error_code": row.get("error_code"),
        "database_verified": len(owned) == 1,
        "evidence_refs": [
            {
                "evidence": _reference(item.get("evidence_id")),
                "source": _reference(item.get("source_id")),
                "url": _reference(item.get("source_url")),
            }
            for item in owned
        ],
    }
    result.update({field: max(0, int(row.get(field) or 0)) for field in COUNT_FIELDS})
    result["passed"] = bool(
        row.get("state") == "completed"
        and row.get("login_state") == "authenticated"
        and persisted == 1
        and result["accepted_count"] == 1
        and result["database_verified"]
    )
    result["result"] = _classification(
        row,
        passed=result["passed"],
        deadline_expired=deadline_expired,
    )
    return result


def run_acceptance(
    service: Any,
    *,
    topic: str,
    platform_timeout_sec: int,
    overall_timeout_sec: int,
    poll_interval_sec: float = 2.0,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    started_at = _now_iso()
    created = service.start_crawl(
        {
            "query_contract": {"topic": topic, "platforms": list(PLATFORMS)},
            "max_notes_per_platform": 1,
            "timeout_sec": int(platform_timeout_sec),
            "allow_interactive_login": True,
            "headless": False,
            "get_comments": False,
            "get_media": False,
            "login_type": "qrcode",
            "notes": "five-platform live acceptance",
        }
    )
    crawl_id = created["crawl_id"]
    deadline = monotonic() + max(1, int(overall_timeout_sec))
    snapshot = service.get_crawl_status({"crawl_id": crawl_id})
    while not _terminal(snapshot) and monotonic() < deadline:
        sleep(max(0.05, float(poll_interval_sec)))
        snapshot = service.get_crawl_status({"crawl_id": crawl_id})

    cleanup = None
    timed_out = not _terminal(snapshot)
    result_snapshot = snapshot
    if timed_out:
        cancelled = service.cancel_job({"crawl_id": crawl_id})
        cleanup = cancelled.get("cleanup")
        snapshot = service.get_crawl_status({"crawl_id": crawl_id})

    platform_order = {platform: index for index, platform in enumerate(PLATFORMS)}
    platform_results = [
        _platform_result(
            service,
            result_snapshot,
            row,
            deadline_expired=timed_out,
        )
        for row in sorted(
            result_snapshot.get("platforms") or (),
            key=lambda item: platform_order.get(str(item.get("platform")), len(PLATFORMS)),
        )
    ]
    process_cleanup = service.verify_process_cleanup({"crawl_id": crawl_id})
    passed = bool(
        not timed_out
        and process_cleanup.get("all_exited") is True
        and all(item["passed"] for item in platform_results)
    )
    return {
        "started_at": started_at,
        "finished_at": _now_iso(),
        "job_id": snapshot.get("job_id", created.get("job_id")),
        "crawl_id": crawl_id,
        "contract_id": snapshot.get("contract_id", created.get("contract_id")),
        "status": "timed_out" if timed_out else snapshot.get("status"),
        "platforms": platform_results,
        "cleanup": cleanup,
        "process_cleanup": process_cleanup,
        "passed": passed,
    }


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--python-executable", type=Path, required=True)
    parser.add_argument("--topic", default="人工智能")
    parser.add_argument("--platform-timeout-sec", type=int, default=300)
    parser.add_argument("--overall-timeout-sec", type=int, default=1800)
    parser.add_argument("--output", type=Path)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = _parse_args(argv)
    project_root = args.project_root.resolve()
    sys.path.insert(0, str(project_root))

    from dotenv import dotenv_values
    from mcp_server.runtime_factory import RuntimeDependencies, build_crawl_service

    environment = {
        str(key): str(value)
        for key, value in dotenv_values(args.env_file).items()
        if value is not None
    }
    environment.update(
        {
            "ENABLE_STRUCTURED_CRAWL": "true",
            "ENABLE_DURABLE_CRAWL_STORE": "true",
            "ENABLE_OWNED_PROCESS_SUPERVISION": "true",
            "ENABLE_STRUCTURED_INSIGHT_EVIDENCE": "false",
            "STRUCTURED_CRAWL_SHADOW_MODE": "true",
        }
    )
    service = build_crawl_service(
        project_root,
        environment=environment,
        dependencies=RuntimeDependencies(python_executable=args.python_executable.resolve()),
    )
    result = run_acceptance(
        service,
        topic=args.topic,
        platform_timeout_sec=args.platform_timeout_sec,
        overall_timeout_sec=args.overall_timeout_sec,
    )
    output = args.output or (
        project_root / ".bettafish" / "acceptance" / f"five-platform-{result['crawl_id']}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
