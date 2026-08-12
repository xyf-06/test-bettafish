from datetime import datetime, timezone

from sqlalchemy import create_engine, text

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.sqlalchemy_evidence import (
    SqlAlchemyEvidenceRepository,
    SqlAlchemyEvidenceVerifier,
)


def _setup_database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'content.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(
            text(
                """CREATE TABLE weibo_note (
                    note_id TEXT PRIMARY KEY,
                    content TEXT,
                    note_url TEXT,
                    source_keyword TEXT,
                    add_ts INTEGER
                )"""
            )
        )
        connection.execute(
            text(
                """INSERT INTO weibo_note
                   (note_id, content, note_url, source_keyword, add_ts)
                   VALUES
                    ('new-good', 'McDonalds new burger tastes good', 'https://wb/new', 'McDonalds new product', 2000),
                    ('new-offtopic-anchored', 'air conditioner discount', 'https://wb/offtopic-anchored', 'McDonalds feedback', 2050),
                    ('new-no-url', 'McDonalds feedback without source URL', NULL, 'McDonalds feedback', 2075),
                    ('new-offtopic', 'air conditioner discount', 'https://wb/offtopic', 'air conditioner', 2100),
                   ('old-good', 'McDonalds historical feedback', 'https://wb/old', 'McDonalds feedback', 500)"""
            )
        )
    return engine


def _contract():
    return QueryContract.from_components(
        original_query="Use Insight to crawl platforms and save report",
        topic="McDonald's",
        topic_aliases=("McDonalds", "MCD"),
        facets=("new product", "feedback"),
        platforms=("wb",),
    )


def test_verifier_links_only_current_window_and_current_anchored_keywords(tmp_path):
    engine = _setup_database(tmp_path)
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")
    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()
    verifier = SqlAlchemyEvidenceVerifier(store, repository)

    counts = verifier.verify(
        crawl_id="crawl-1",
        contract=contract,
        platform="wb",
        keywords=(
            "McDonald's",
            "McDonalds new product",
            "McDonalds feedback",
            "MCD feedback",
        ),
        started_at=datetime.fromtimestamp(1, tz=timezone.utc).isoformat(),
    )

    assert counts == {
        "matched_count": 3,
        "fetched_count": 3,
        "persisted_count": 3,
        "linked_count": 3,
        "accepted_count": 1,
        "rejected_count": 2,
        "duplicate_count": 0,
    }
    items = repository.query(crawl_id="crawl-1", accepted=True)
    assert [item["source_id"] for item in items] == ["new-good"]
    assert items[0]["database_verified"] is True
    rejected = repository.query(crawl_id="crawl-1", accepted=False)
    assert {item["source_id"] for item in rejected} == {
        "new-offtopic-anchored",
        "new-no-url",
    }
    reasons = {item["source_id"]: item["rejection_reason"] for item in rejected}
    assert reasons == {
        "new-offtopic-anchored": "topic_or_alias_not_found",
        "new-no-url": "missing_source_url",
    }


def test_verifier_does_not_use_original_prompt_terms_as_evidence_anchors(tmp_path):
    engine = _setup_database(tmp_path)
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")
    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()
    verifier = SqlAlchemyEvidenceVerifier(store, repository)

    counts = verifier.verify(
        crawl_id="crawl-1",
        contract=contract,
        platform="wb",
        keywords=("air conditioner",),
        started_at="1970-01-01T00:00:01+00:00",
    )

    assert counts["accepted_count"] == 0
    assert repository.query(crawl_id="crawl-1") == []


def test_repeated_verification_is_idempotent_and_counts_duplicates(tmp_path):
    engine = _setup_database(tmp_path)
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-1")
    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()
    verifier = SqlAlchemyEvidenceVerifier(store, repository)
    arguments = dict(
        crawl_id="crawl-1",
        contract=contract,
        platform="wb",
        keywords=("McDonalds new product",),
        started_at="1970-01-01T00:00:01+00:00",
    )

    first = verifier.verify(**arguments)
    second = verifier.verify(**arguments)

    assert first["linked_count"] == 1
    assert first["duplicate_count"] == 0
    assert second["linked_count"] == 0
    assert second["duplicate_count"] == 1
    assert len(repository.query(crawl_id="crawl-1")) == 1


def test_repository_query_never_falls_back_to_another_crawl(tmp_path):
    engine = _setup_database(tmp_path)
    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()

    assert repository.query(crawl_id="unknown") == []
