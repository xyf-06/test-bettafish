import json

import pytest

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.crawl_reports import StructuredCrawlReportService
from mcp_server.error_codes import StructuredCrawlError


class EvidenceRepository:
    def __init__(self, items):
        self.items = items
        self.calls = []

    def query(self, **filters):
        self.calls.append(filters)
        return [
            item
            for item in self.items
            if item["crawl_id"] == filters["crawl_id"]
            and (filters.get("accepted") is None or item["accepted"] == filters["accepted"])
        ]


def _contract(topic="Acme"):
    return QueryContract.from_components(
        original_query=f"Analyze {topic}",
        topic=topic,
        topic_aliases=(topic.upper(),),
        facets=("feedback",),
        platforms=("wb", "bili"),
    )


def _evidence(crawl_id, evidence_id, platform="wb"):
    return {
        "evidence_id": evidence_id,
        "crawl_id": crawl_id,
        "contract_id": "unused-by-fixture",
        "platform": platform,
        "source_id": f"source-{evidence_id}",
        "source_url": f"https://example.test/{evidence_id}",
        "title": f"Title {evidence_id}",
        "content": f"Raw evidence {evidence_id} states 12 responses.",
        "accepted": True,
    }


def test_zero_accepted_evidence_blocks_report_creation(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    store.create_crawl(_contract(), crawl_id="crawl-1", job_id="job-1")
    service = StructuredCrawlReportService(
        store, EvidenceRepository([]), reports_root=tmp_path / "reports"
    )

    with pytest.raises(StructuredCrawlError) as exc_info:
        service.publish("crawl-1")

    assert exc_info.value.code == "NO_RELEVANT_EVIDENCE"
    assert list((tmp_path / "reports").glob("*")) == []


def test_report_is_bound_to_current_ids_and_deterministic_evidence(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1", job_id="job-1")
    evidence = [_evidence("crawl-1", "e-1", "wb"), _evidence("crawl-1", "e-2", "bili")]
    service = StructuredCrawlReportService(
        store, EvidenceRepository(evidence), reports_root=tmp_path / "reports"
    )

    binding = service.publish("crawl-1")
    report = service.read("crawl-1")
    snapshot = store.get_crawl("crawl-1")

    assert binding["job_id"] == "job-1"
    assert binding["crawl_id"] == "crawl-1"
    assert binding["contract_id"] == contract.contract_id
    assert binding["evidence_ids"] == ["e-1", "e-2"]
    assert snapshot["report_binding"] == binding
    assert "当前任务有效证据总数：2" in report["content"]
    assert "bili: 1" in report["content"]
    assert "wb: 1" in report["content"]
    assert "Raw evidence e-1 states 12 responses." in report["content"]
    metadata = json.loads(report["content"].splitlines()[1].removeprefix("metadata: "))
    assert metadata["evidence_ids"] == ["e-1", "e-2"]


def test_concurrent_crawls_cannot_read_each_others_report(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    store.create_crawl(_contract("Acme"), crawl_id="crawl-1", job_id="job-1")
    store.create_crawl(_contract("Beta"), crawl_id="crawl-2", job_id="job-2")
    repository = EvidenceRepository([
        _evidence("crawl-1", "e-1"),
        _evidence("crawl-2", "e-2"),
    ])
    service = StructuredCrawlReportService(store, repository, reports_root=tmp_path / "reports")
    first = service.publish("crawl-1")
    second = service.publish("crawl-2")

    assert first["report_path"] != second["report_path"]
    assert "e-2" not in service.read("crawl-1")["content"]
    assert "e-1" not in service.read("crawl-2")["content"]


def test_read_rejects_tampered_report_metadata(tmp_path):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    store.create_crawl(_contract(), crawl_id="crawl-1", job_id="job-1")
    service = StructuredCrawlReportService(
        store,
        EvidenceRepository([_evidence("crawl-1", "e-1")]),
        reports_root=tmp_path / "reports",
    )
    binding = service.publish("crawl-1")
    path = tmp_path / "reports" / binding["report_path"]
    path.write_text(path.read_text(encoding="utf-8").replace("job-1", "job-other"), encoding="utf-8")

    with pytest.raises(StructuredCrawlError) as exc_info:
        service.read("crawl-1")

    assert exc_info.value.code == "REPORT_OWNERSHIP_FAILED"
