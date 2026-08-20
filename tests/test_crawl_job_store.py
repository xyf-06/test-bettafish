import sqlite3
from datetime import datetime, timezone

import pytest

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore, OutOfOrderEvent


@pytest.fixture
def store(tmp_path):
    return CrawlJobStore(tmp_path / "crawl-jobs.sqlite3")


@pytest.fixture
def contract():
    return QueryContract.from_components(
        original_query="analyze Acme feedback",
        topic="Acme",
        topic_aliases=("ACME",),
        facets=("feedback",),
        platforms=("wb", "bili"),
    )


def test_create_crawl_persists_contract_and_independent_platform_rows(store, contract):
    created = store.create_crawl(contract, crawl_id="crawl-1")
    snapshot = store.get_crawl("crawl-1")

    assert created["crawl_id"] == "crawl-1"
    assert snapshot["contract_id"] == contract.contract_id
    assert snapshot["status"] == "queued"
    assert [row["platform"] for row in snapshot["platforms"]] == ["bili", "wb"]
    assert {row["state"] for row in snapshot["platforms"]} == {"queued"}
    assert {row["fetch_state"] for row in snapshot["platforms"]} == {"queued"}
    assert {row["fetch_source"] for row in snapshot["platforms"]} == {"none"}
    assert {row["verification_required"] for row in snapshot["platforms"]} == {0}


def test_platform_outcome_fields_are_persisted_without_changing_execution_state(store, contract):
    store.create_crawl(contract, crawl_id="crawl-1")
    store.update_platform(
        "crawl-1",
        "wb",
        fetch_state="verification_required",
        fetch_source="api",
        response_class="PLATFORM_VERIFICATION_REQUIRED",
        probe_reason="captcha response",
        verification_required=True,
    )

    row = next(item for item in store.get_crawl("crawl-1")["platforms"] if item["platform"] == "wb")
    assert row["state"] == "queued"
    assert row["fetch_state"] == "verification_required"
    assert row["fetch_source"] == "api"
    assert row["response_class"] == "PLATFORM_VERIFICATION_REQUIRED"
    assert row["probe_reason"] == "captcha response"
    assert row["verification_required"] == 1


def test_append_event_is_idempotent_and_rejects_out_of_order_sequence(store, contract):
    store.create_crawl(contract, crawl_id="crawl-1")

    assert store.append_event(
        "crawl-1", "wb", event_id="event-1", sequence=1,
        event_type="login_probe_started", payload={"attempt": 1},
    ) is True
    assert store.append_event(
        "crawl-1", "wb", event_id="event-1", sequence=1,
        event_type="login_probe_started", payload={"attempt": 1},
    ) is False
    with pytest.raises(OutOfOrderEvent):
        store.append_event(
            "crawl-1", "wb", event_id="event-0", sequence=0,
            event_type="created", payload={},
        )

    assert len(store.list_events("crawl-1")) == 1


def test_platform_updates_are_isolated_and_aggregate_partial_success(store, contract):
    store.create_crawl(contract, crawl_id="crawl-1")
    for target in ("probing_login", "authenticated", "crawling", "verifying", "completed"):
        store.update_platform("crawl-1", "wb", state=target)
    store.update_platform("crawl-1", "wb", accepted_count=4, linked_count=5)
    store.update_platform("crawl-1", "bili", state="probing_login")
    store.update_platform("crawl-1", "bili", state="failed", error_code="LOGIN_REQUIRED")

    snapshot = store.get_crawl("crawl-1")
    by_platform = {row["platform"]: row for row in snapshot["platforms"]}

    assert snapshot["status"] == "partial_success"
    assert by_platform["wb"]["accepted_count"] == 4
    assert by_platform["bili"]["accepted_count"] == 0
    assert by_platform["bili"]["error_code"] == "LOGIN_REQUIRED"


def test_get_crawl_is_read_only(store, contract):
    store.create_crawl(contract, crawl_id="crawl-1")
    before = sqlite3.connect(store.path).execute(
        "SELECT updated_at FROM crawl_runs WHERE crawl_id = ?", ("crawl-1",)
    ).fetchone()[0]

    store.get_crawl("crawl-1")
    store.get_crawl("crawl-1")

    after = sqlite3.connect(store.path).execute(
        "SELECT updated_at FROM crawl_runs WHERE crawl_id = ?", ("crawl-1",)
    ).fetchone()[0]
    assert after == before


def test_apply_event_updates_state_and_counts_exactly_once(store, contract):
    store.create_crawl(contract, crawl_id="crawl-1")

    assert store.apply_event(
        "crawl-1",
        "wb",
        event_id="event-1",
        sequence=1,
        event_type="login_probe_started",
        payload={"state": "probing_login", "matched_count": 3},
    ) is True
    assert store.apply_event(
        "crawl-1",
        "wb",
        event_id="event-1",
        sequence=1,
        event_type="login_probe_started",
        payload={"state": "probing_login", "matched_count": 3},
    ) is False

    row = next(
        item for item in store.get_crawl("crawl-1")["platforms"] if item["platform"] == "wb"
    )
    assert row["state"] == "probing_login"
    assert row["matched_count"] == 3


def test_apply_event_rejects_sequence_gaps_without_partial_updates(store, contract):
    store.create_crawl(contract, crawl_id="crawl-1")

    with pytest.raises(OutOfOrderEvent):
        store.apply_event(
            "crawl-1",
            "wb",
            event_id="event-2",
            sequence=2,
            event_type="crawl_started",
            payload={"state": "probing_login", "accepted_count": 99},
        )

    row = next(
        item for item in store.get_crawl("crawl-1")["platforms"] if item["platform"] == "wb"
    )
    assert row["state"] == "queued"
    assert row["accepted_count"] == 0


def test_status_can_classify_stale_heartbeat_without_mutating_database(store, contract):
    store.create_crawl(contract, crawl_id="crawl-1")
    store.update_platform(
        "crawl-1",
        "wb",
        state="probing_login",
        heartbeat_at="2026-08-12T10:00:00Z",
    )
    store.update_platform("crawl-1", "wb", state="authenticated")
    store.update_platform("crawl-1", "wb", state="crawling")

    snapshot = store.get_crawl(
        "crawl-1",
        stale_after_sec=30,
        now=datetime(2026, 8, 12, 10, 1, tzinfo=timezone.utc),
    )
    row = next(item for item in snapshot["platforms"] if item["platform"] == "wb")

    assert row["state"] == "stale"
    assert row["stored_state"] == "crawling"
    assert row["heartbeat_age_sec"] == 60
    stored = sqlite3.connect(store.path).execute(
        "SELECT state FROM crawl_platform_runs WHERE crawl_id = ? AND platform = ?",
        ("crawl-1", "wb"),
    ).fetchone()[0]
    assert stored == "crawling"
