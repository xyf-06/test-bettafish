import sqlite3

import pytest

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_evidence import (
    CrawlEvidenceRepository,
    EvidenceLink,
    EvidenceOwnershipError,
    SourceContentNotFound,
)
from mcp_server.crawl_job_store import CrawlJobStore


@pytest.fixture
def content_db(tmp_path):
    path = tmp_path / "content.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE weibo_note (
            note_id TEXT PRIMARY KEY, content TEXT, note_url TEXT,
            source_keyword TEXT, add_ts INTEGER
        );
        CREATE TABLE zhihu_content (
            content_id TEXT PRIMARY KEY, title TEXT, content_text TEXT,
            content_url TEXT, source_keyword TEXT, add_ts INTEGER
        );
        """
    )
    connection.executemany(
        """INSERT INTO weibo_note
           (note_id, content, note_url, source_keyword, add_ts)
           VALUES (?, ?, ?, ?, ?)""",
        [
            ("wb-1", "Acme new product tastes good", "https://wb/1", "Acme new product", 100),
            ("wb-2", "Unrelated old item", "https://wb/2", "other", 50),
        ],
    )
    connection.execute(
        """INSERT INTO zhihu_content
           (content_id, title, content_text, content_url, source_keyword, add_ts)
           VALUES (?, ?, ?, ?, ?, ?)""",
        ("zh-1", "Acme review", "Detailed feedback", "https://zhihu/1", "Acme feedback", 110),
    )
    connection.commit()
    connection.close()
    return path


@pytest.fixture
def repository(content_db):
    repository = CrawlEvidenceRepository.sqlite(content_db)
    repository.initialize_schema()
    return repository


@pytest.fixture
def store(tmp_path):
    return CrawlJobStore(tmp_path / "jobs.sqlite3")


def _contract(platforms=("wb", "zhihu")):
    return QueryContract.from_components(
        original_query="analyze Acme",
        topic="Acme",
        topic_aliases=("ACME",),
        facets=("new product", "feedback"),
        platforms=platforms,
    )


def test_link_requires_source_row_and_returns_database_verified_evidence(repository):
    link = EvidenceLink(
        crawl_id="crawl-1",
        contract_id="contract-1",
        platform="wb",
        content_type="content",
        source_id="wb-1",
        requested_keyword="Acme new product",
        fetched_at="2026-08-12T10:00:00Z",
        relevance_score=0.91,
        accepted=True,
    )

    evidence = repository.link_existing(link)

    assert evidence["database_verified"] is True
    assert evidence["source_id"] == "wb-1"
    assert evidence["content"] == "Acme new product tastes good"
    assert evidence["source_url"] == "https://wb/1"


def test_link_rejects_missing_source_and_does_not_create_evidence(repository):
    link = EvidenceLink(
        crawl_id="crawl-1",
        contract_id="contract-1",
        platform="wb",
        content_type="content",
        source_id="missing",
        requested_keyword="Acme",
        fetched_at="2026-08-12T10:00:00Z",
        relevance_score=0.9,
        accepted=True,
    )

    with pytest.raises(SourceContentNotFound):
        repository.link_existing(link)

    assert repository.query(crawl_id="crawl-1") == []


def test_same_content_can_link_to_two_crawls_but_duplicate_link_is_idempotent(repository):
    common = dict(
        contract_id="contract-1",
        platform="wb",
        content_type="content",
        source_id="wb-1",
        requested_keyword="Acme",
        fetched_at="2026-08-12T10:00:00Z",
        relevance_score=0.9,
        accepted=True,
    )

    first = repository.link_existing(EvidenceLink(crawl_id="crawl-1", **common))
    duplicate = repository.link_existing(EvidenceLink(crawl_id="crawl-1", **common))
    second_crawl = repository.link_existing(EvidenceLink(crawl_id="crawl-2", **common))

    assert duplicate["evidence_id"] == first["evidence_id"]
    assert second_crawl["evidence_id"] != first["evidence_id"]
    assert len(repository.query(crawl_id="crawl-1")) == 1
    assert len(repository.query(crawl_id="crawl-2")) == 1


def test_query_is_strictly_scoped_to_crawl_and_filters_platform_and_acceptance(repository):
    links = [
        EvidenceLink("crawl-1", "contract-1", "wb", "content", "wb-1", "Acme", "2026-08-12T10:00:00Z", 0.9, True),
        EvidenceLink("crawl-1", "contract-1", "zhihu", "content", "zh-1", "Acme", "2026-08-12T10:01:00Z", 0.4, False, "LOW_RELEVANCE"),
        EvidenceLink("crawl-2", "contract-2", "wb", "content", "wb-2", "other", "2026-08-12T10:02:00Z", 0.8, True),
    ]
    for link in links:
        repository.link_existing(link)

    items = repository.query(crawl_id="crawl-1", platform="wb", accepted=True)

    assert [(item["crawl_id"], item["platform"], item["source_id"]) for item in items] == [
        ("crawl-1", "wb", "wb-1")
    ]


def test_link_for_job_enforces_crawl_contract_and_platform_ownership(store, repository):
    contract = _contract(platforms=("wb",))
    store.create_crawl(contract, crawl_id="crawl-1")
    link = EvidenceLink(
        crawl_id="crawl-1",
        contract_id="wrong-contract",
        platform="wb",
        content_type="content",
        source_id="wb-1",
        requested_keyword="Acme",
        fetched_at="2026-08-12T10:00:00Z",
        relevance_score=0.9,
        accepted=True,
    )

    with pytest.raises(EvidenceOwnershipError):
        repository.link_for_job(store, link)

    assert repository.query(crawl_id="crawl-1") == []


def test_schema_has_required_uniqueness_and_lookup_indexes(content_db, repository):
    connection = sqlite3.connect(content_db)
    indexes = connection.execute("PRAGMA index_list(crawl_evidence_links)").fetchall()
    connection.close()

    names = {row[1] for row in indexes}
    assert "uq_crawl_evidence_source_keyword" in names
    assert "idx_crawl_evidence_accepted" in names
    assert "idx_crawl_evidence_source" in names
    assert "idx_crawl_evidence_contract" in names
