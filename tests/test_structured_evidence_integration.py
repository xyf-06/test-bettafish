from sqlalchemy import create_engine, text

from InsightEngine.utils.query_contract import QueryContract
from mcp_server.crawl_job_store import CrawlJobStore
from mcp_server.sqlalchemy_evidence import (
    SqlAlchemyEvidenceRepository,
    SqlAlchemyEvidenceVerifier,
)


PLATFORM_ROWS = {
    "wb": ("weibo_note", "note_id", "content", "note_url", "wb-1"),
    "zhihu": ("zhihu_content", "content_id", "content_text", "content_url", "zhihu-1"),
    "bili": ("bilibili_video", "video_id", "desc", "video_url", "bili-1"),
    "xhs": ("xhs_note", "note_id", "desc", "note_url", "xhs-1"),
    "dy": ("douyin_aweme", "aweme_id", "desc", "aweme_url", "dy-1"),
}


def _database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'content.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE weibo_note ("
                "note_id TEXT PRIMARY KEY, content TEXT, note_url TEXT, "
                "source_keyword TEXT, add_ts INTEGER, last_modify_ts INTEGER)"
            )
        )
        for table, id_column, content_column, url_column in (
            ("zhihu_content", "content_id", "content_text", "content_url"),
            ("bilibili_video", "video_id", "desc", "video_url"),
            ("xhs_note", "note_id", "desc", "note_url"),
            ("douyin_aweme", "aweme_id", "desc", "aweme_url"),
        ):
            connection.execute(
                text(
                    f"CREATE TABLE {table} ("
                    f"{id_column} TEXT PRIMARY KEY, title TEXT, {content_column} TEXT, "
                    f"{url_column} TEXT, source_keyword TEXT, add_ts INTEGER, "
                    "last_modify_ts INTEGER)"
                )
            )
        for platform, (table, id_column, content_column, url_column, source_id) in PLATFORM_ROWS.items():
            title_columns = "" if platform == "wb" else "title, "
            title_values = "" if platform == "wb" else ":title, "
            connection.execute(
                text(
                    f"INSERT INTO {table} "
                    f"({id_column}, {title_columns}{content_column}, {url_column}, "
                    "source_keyword, add_ts, last_modify_ts) "
                    f"VALUES (:source_id, {title_values}:content, :url, :keyword, "
                    ":add_ts, :last_modify_ts)"
                ),
                {
                    "source_id": source_id,
                    "title": "Acme new product feedback",
                    "content": "Acme customers discuss new product feedback",
                    "url": f"https://example.test/{platform}/{source_id}",
                    "keyword": "Acme feedback",
                    "add_ts": 2_000,
                    "last_modify_ts": 2_000,
                },
            )
    return engine


def _contract():
    return QueryContract.from_components(
        original_query="Analyze Acme product feedback without historical reports",
        topic="Acme",
        topic_aliases=("ACME Corp",),
        facets=("feedback",),
        platforms=tuple(PLATFORM_ROWS),
    )


def test_all_five_platform_tables_link_and_read_back_current_evidence(tmp_path):
    engine = _database(tmp_path)
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-five", job_id="job-five")
    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()
    verifier = SqlAlchemyEvidenceVerifier(store, repository)

    for platform in contract.platforms:
        counts = verifier.verify(
            crawl_id="crawl-five",
            contract=contract,
            platform=platform,
            keywords=("Acme feedback",),
            started_at="1970-01-01T00:00:01+00:00",
        )
        assert counts == {
            "matched_count": 1,
            "fetched_count": 1,
            "persisted_count": 1,
            "linked_count": 1,
            "accepted_count": 1,
            "rejected_count": 0,
            "duplicate_count": 0,
        }

    items = repository.query(crawl_id="crawl-five", accepted=True, limit=20)
    assert {item["platform"] for item in items} == set(PLATFORM_ROWS)
    assert all(item["contract_id"] == contract.contract_id for item in items)
    assert all(item["database_verified"] is True for item in items)
    assert all(item["source_url"].startswith("https://example.test/") for item in items)
    assert all(item["fetch_source"] == "api" for item in items)


def test_facet_match_increases_recorded_relevance_score(tmp_path):
    engine = _database(tmp_path)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO weibo_note "
                "(note_id, content, note_url, source_keyword, add_ts, last_modify_ts) "
                "VALUES ('wb-topic-only', 'Acme announced an event', "
                "'https://example.test/wb/topic-only', 'Acme', 2100, 2100)"
            )
        )
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-score", job_id="job-score")
    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()
    verifier = SqlAlchemyEvidenceVerifier(store, repository)

    verifier.verify(
        crawl_id="crawl-score",
        contract=contract,
        platform="wb",
        keywords=("Acme", "Acme feedback"),
        started_at="1970-01-01T00:00:01+00:00",
    )

    items = repository.query(crawl_id="crawl-score", accepted=True)
    scores = {item["source_id"]: item["relevance_score"] for item in items}
    assert scores["wb-1"] == 1.0
    assert scores["wb-topic-only"] == 0.75


def test_refetched_existing_content_uses_last_modify_timestamp(tmp_path):
    engine = _database(tmp_path)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE zhihu_content SET add_ts = 500, last_modify_ts = 2500 "
                "WHERE content_id = 'zhihu-1'"
            )
        )
    store = CrawlJobStore(tmp_path / "jobs.sqlite3")
    contract = _contract()
    store.create_crawl(contract, crawl_id="crawl-refetch", job_id="job-refetch")
    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()
    verifier = SqlAlchemyEvidenceVerifier(store, repository)

    counts = verifier.verify(
        crawl_id="crawl-refetch",
        contract=contract,
        platform="zhihu",
        keywords=("Acme feedback",),
        started_at="1970-01-01T00:00:02+00:00",
    )

    assert counts["matched_count"] == 1
    assert counts["accepted_count"] == 1
