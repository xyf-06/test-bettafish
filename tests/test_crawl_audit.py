import json

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_audit import CrawlAuditLog
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.crawl_service import CrawlService


class Executor:
    def start(self, crawl_id, contract, options):
        return None

    def cancel(self, crawl_id):
        return {"terminated": [], "borrowed": [], "mismatched": [], "failed": []}


class FailingExecutor(Executor):
    def cancel(self, crawl_id):
        return {"terminated": [], "borrowed": [], "mismatched": [], "failed": [123]}


class Probe:
    def check(self, platform):
        return "authenticated"


class Evidence:
    def query(self, **filters):
        return []


def test_audit_log_redacts_secrets_and_keeps_task_ownership(tmp_path):
    audit = CrawlAuditLog(tmp_path / "audit.jsonl")

    audit.record(
        "crawl_started",
        job_id="job-1",
        crawl_id="crawl-1",
        contract_id="contract-1",
        platform="wb",
        cookie="session=secret",
        password="db-secret",
        query="full private prompt",
        result="queued",
    )

    row = json.loads((tmp_path / "audit.jsonl").read_text(encoding="utf-8"))
    assert row["job_id"] == "job-1"
    assert row["crawl_id"] == "crawl-1"
    assert row["contract_id"] == "contract-1"
    assert row["platform"] == "wb"
    assert row["result"] == "queued"
    assert row["cookie"] == "<redacted>"
    assert row["password"] == "<redacted>"
    assert row["query"] == "<redacted>"


def test_audit_log_supports_all_required_operation_families(tmp_path):
    audit = CrawlAuditLog(tmp_path / "audit.jsonl")
    events = [
        "crawl_started",
        "login_probed",
        "cancellation_requested",
        "evidence_linked",
        "report_bound",
        "process_cleaned",
    ]

    for event in events:
        audit.record(event, crawl_id="crawl-1")

    rows = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [row["event"] for row in rows] == events


def test_crawl_service_records_task_login_evidence_and_cancellation_operations(tmp_path):
    audit = CrawlAuditLog(tmp_path / "audit.jsonl")
    service = CrawlService(
        CrawlJobStore(tmp_path / "jobs.sqlite3"),
        executor=Executor(),
        login_probe=Probe(),
        evidence_repository=Evidence(),
        audit=audit,
    )
    contract = QueryContract.from_components(
        original_query="private prompt",
        topic="Acme",
        platforms=("wb",),
    )
    created = service.start_crawl(
        {
            "query_contract": {
                "original_query": contract.original_query,
                "topic": contract.topic,
                "topic_aliases": list(contract.topic_aliases),
                "facets": list(contract.facets),
                "platforms": list(contract.platforms),
                "date_range": dict(contract.date_range),
                "contract_version": contract.contract_version,
                "contract_id": contract.contract_id,
            }
        }
    )
    service.check_platform_login({"platform": "wb"})
    service.query_crawl_evidence({"crawl_id": created["crawl_id"], "accepted": True})
    service.cancel_job({"crawl_id": created["crawl_id"]})

    rows = [
        json.loads(line)
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [row["event"] for row in rows] == [
        "crawl_started",
        "login_probed",
        "evidence_queried",
        "process_cleaned",
        "cancellation_requested",
    ]
    assert all(row.get("crawl_id") == created["crawl_id"] for row in (rows[0], rows[2], rows[3]))
    assert "private prompt" not in (tmp_path / "audit.jsonl").read_text(encoding="utf-8")


def test_cleanup_failure_is_audited_before_error_is_returned(tmp_path):
    audit = CrawlAuditLog(tmp_path / "audit.jsonl")
    service = CrawlService(
        CrawlJobStore(tmp_path / "jobs.sqlite3"),
        executor=FailingExecutor(),
        audit=audit,
    )
    contract = QueryContract.from_components(
        original_query="private prompt",
        topic="Acme",
        platforms=("wb",),
    )
    created = service.start_crawl(
        {
            "query_contract": {
                "topic": contract.topic,
                "platforms": list(contract.platforms),
                "contract_id": contract.contract_id,
            }
        }
    )

    try:
        service.cancel_job({"crawl_id": created["crawl_id"]})
    except Exception:
        pass

    rows = [
        json.loads(line)
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    cleanup = next(row for row in rows if row["event"] == "process_cleaned")
    cancellation = next(row for row in rows if row["event"] == "cancellation_requested")
    assert cleanup["result"] == "failed"
    assert cleanup["failed_count"] == 1
    assert cancellation["cleanup_verified"] is False
