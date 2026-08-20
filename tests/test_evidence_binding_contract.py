import sqlite3

import pytest

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_evidence import CrawlEvidenceRepository, EvidenceLink
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.crawl_reports import StructuredCrawlReportService
from mcp_server.error_codes import REPORT_OWNERSHIP_FAILED, StructuredCrawlError


def _contract():
    return QueryContract.from_components(
        original_query="Analyze Acme feedback",
        topic="Acme",
        facets=("feedback",),
        platforms=("wb",),
    )


def _content_database(path):
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE weibo_note (
                note_id TEXT PRIMARY KEY,
                content TEXT,
                note_url TEXT,
                source_keyword TEXT,
                add_ts INTEGER
            )"""
        )
        connection.execute(
            """INSERT INTO weibo_note
               (note_id, content, note_url, source_keyword, add_ts)
               VALUES ('wb-1', 'Acme feedback', 'https://wb/1', 'Acme feedback', 2000)"""
        )


def test_job_link_snapshots_all_required_evidence_bindings(tmp_path):
    content_path = tmp_path / "content.sqlite3"
    _content_database(content_path)
    repository = CrawlEvidenceRepository.sqlite(content_path)
    repository.initialize_schema()
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1", job_id="job-1")

    repository.link_for_job(
        store,
        EvidenceLink(
            crawl_id="crawl-1",
            contract_id=contract.contract_id,
            platform="wb",
            content_type="content",
            source_id="wb-1",
            requested_keyword="Acme feedback",
            fetched_at="2026-08-13T08:00:00Z",
            relevance_score=1.0,
            accepted=True,
        ),
    )

    item = repository.query(crawl_id="crawl-1", accepted=True)[0]
    assert item["job_id"] == "job-1"
    assert item["query_keyword"] == "Acme feedback"
    assert item["fetch_source"] == "api"
    assert item["fetched_at"] == "2026-08-13T08:00:00Z"
    assert item["source_url"] == "https://wb/1"


class _EvidenceRepository:
    def __init__(self, item):
        self.item = item

    def query(self, **_filters):
        return [self.item]


@pytest.mark.parametrize("missing", ["job_id", "query_keyword", "source_url"])
def test_report_rejects_accepted_evidence_without_required_binding(tmp_path, missing):
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1", job_id="job-1")
    item = {
        "evidence_id": "e-1",
        "job_id": "job-1",
        "crawl_id": "crawl-1",
        "contract_id": contract.contract_id,
        "platform": "wb",
        "query_keyword": "Acme feedback",
        "fetch_source": "api",
        "fetched_at": "2026-08-13T08:00:00Z",
        "source_url": "https://wb/1",
        "source_id": "wb-1",
        "content": "Acme feedback",
        "accepted": True,
    }
    item[missing] = ""
    service = StructuredCrawlReportService(
        store,
        _EvidenceRepository(item),
        reports_root=tmp_path / "reports",
    )

    with pytest.raises(StructuredCrawlError) as exc_info:
        service.publish("crawl-1")

    assert exc_info.value.code == REPORT_OWNERSHIP_FAILED
    assert not (tmp_path / "reports").exists()
