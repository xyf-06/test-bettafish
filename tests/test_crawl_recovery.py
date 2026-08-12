from datetime import datetime, timezone

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.crawl_recovery import CrawlRecoveryScanner
from mcp_server.process_supervisor import ProcessIdentity


class Inspector:
    def __init__(self, identities):
        self.identities = identities

    def inspect(self, pid):
        return self.identities.get(pid)


class Supervisor:
    def __init__(self, rows, inspector):
        self.rows = rows
        self.inspector = inspector

    def list_processes(self, crawl_id):
        return [row for row in self.rows if row["crawl_id"] == crawl_id]


def _store(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = QueryContract.from_components(
        original_query="Acme",
        topic="Acme",
        platforms=("wb",),
    )
    store.create_crawl(contract, crawl_id="crawl-1")
    store.update_platform(
        "crawl-1",
        "wb",
        state="probing_login",
        heartbeat_at="2026-08-12T10:00:00Z",
    )
    store.update_platform("crawl-1", "wb", state="authenticated")
    store.update_platform("crawl-1", "wb", state="crawling")
    return store


def _process(identity):
    return {
        "crawl_id": "crawl-1",
        "platform": "wb",
        "pid": identity.pid,
        "started_at": identity.started_at,
        "command_fingerprint": identity.command_fingerprint,
        "ownership": "owned",
        "cleanup_status": "registered",
    }


def test_recovery_gives_matching_live_worker_a_recovery_window(tmp_path):
    store = _store(tmp_path)
    identity = ProcessIdentity(123, "2026-08-12T09:59:00Z", "fp")
    scanner = CrawlRecoveryScanner(
        store,
        Supervisor([_process(identity)], Inspector({123: identity})),
        stale_after_sec=30,
        retry_budget=1,
    )

    actions = scanner.scan(
        now=datetime(2026, 8, 12, 10, 1, tzinfo=timezone.utc)
    )

    assert actions == [{"crawl_id": "crawl-1", "platform": "wb", "action": "recovery_window"}]
    assert store.get_crawl("crawl-1")["platforms"][0]["state"] == "crawling"


def test_recovery_retries_dead_worker_then_fails_when_budget_is_exhausted(tmp_path):
    store = _store(tmp_path)
    identity = ProcessIdentity(123, "2026-08-12T09:59:00Z", "fp")
    supervisor = Supervisor([_process(identity)], Inspector({}))
    scanner = CrawlRecoveryScanner(store, supervisor, stale_after_sec=30, retry_budget=1)
    now = datetime(2026, 8, 12, 10, 1, tzinfo=timezone.utc)

    first = scanner.scan(now=now)
    assert first[0]["action"] == "retry"
    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "retrying"
    assert row["retry_count"] == 1

    store.update_platform(
        "crawl-1", "wb", state="crawling", heartbeat_at="2026-08-12T10:00:00Z"
    )
    second = scanner.scan(now=now)
    assert second[0]["action"] == "failed"
    row = store.get_crawl("crawl-1")["platforms"][0]
    assert row["state"] == "failed"
    assert row["error_code"] == "WORKER_LOST"
