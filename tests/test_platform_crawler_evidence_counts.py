from datetime import datetime
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine, text


DEEP_CRAWLING_ROOT = (
    Path(__file__).parents[1] / "MindSpider" / "DeepSentimentCrawling"
)


def _platform_crawler_module():
    root = str(DEEP_CRAWLING_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module("platform_crawler")


def test_count_crawl_evidence_is_bound_to_window_keyword_and_parent():
    module = _platform_crawler_module()
    started_at = datetime(2026, 8, 17, 10, 0, 0)
    finished_at = datetime(2026, 8, 17, 10, 0, 1)
    window_start = int(started_at.timestamp() * 1000)
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE TABLE zhihu_content (
                    id INTEGER PRIMARY KEY,
                    content_id TEXT NOT NULL,
                    source_keyword TEXT NOT NULL,
                    last_modify_ts BIGINT NOT NULL
                )
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TABLE zhihu_comment (
                    id INTEGER PRIMARY KEY,
                    comment_id TEXT NOT NULL,
                    content_id TEXT NOT NULL,
                    last_modify_ts BIGINT NOT NULL
                )
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO zhihu_content
                    (id, content_id, source_keyword, last_modify_ts)
                VALUES
                    (1, 'answer-current', :keyword, :current),
                    (2, 'answer-other-keyword', 'other', :current),
                    (3, 'answer-old', :keyword, :old)
                """
            ),
            {
                "keyword": "小米汽车",
                "current": window_start + 500,
                "old": window_start - 1,
            },
        )
        connection.execute(
            text(
                """
                INSERT INTO zhihu_comment
                    (id, comment_id, content_id, last_modify_ts)
                VALUES
                    (1, 'comment-current', 'answer-current', :current),
                    (2, 'comment-other-parent', 'answer-other-keyword', :current),
                    (3, 'comment-old', 'answer-current', :old)
                """
            ),
            {"current": window_start + 600, "old": window_start - 1},
        )

    crawler = object.__new__(module.PlatformCrawler)
    crawler._create_evidence_engine = lambda: engine

    counts = crawler._count_crawl_evidence(
        "zhihu",
        ["小米汽车"],
        started_at,
        finished_at,
    )

    assert counts == {"notes_count": 1, "comments_count": 1}


def test_count_historical_evidence_ignores_window_but_requires_keyword_parent():
    module = _platform_crawler_module()
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE TABLE zhihu_content (
                    id INTEGER PRIMARY KEY,
                    content_id TEXT NOT NULL,
                    source_keyword TEXT NOT NULL,
                    last_modify_ts BIGINT NOT NULL
                )
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TABLE zhihu_comment (
                    id INTEGER PRIMARY KEY,
                    comment_id TEXT NOT NULL,
                    content_id TEXT NOT NULL,
                    last_modify_ts BIGINT NOT NULL
                )
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO zhihu_content
                    (id, content_id, source_keyword, last_modify_ts)
                VALUES
                    (1, 'answer-current', :keyword, 1786701600500),
                    (2, 'answer-old', :keyword, 1786000000000),
                    (3, 'answer-other-keyword', 'other', 1786701600500)
                """
            ),
            {"keyword": "灏忕背姹借溅"},
        )
        connection.execute(
            text(
                """
                INSERT INTO zhihu_comment
                    (id, comment_id, content_id, last_modify_ts)
                VALUES
                    (1, 'comment-current', 'answer-current', 1786701600600),
                    (2, 'comment-old-parent', 'answer-old', 1786000000100),
                    (3, 'comment-other-parent', 'answer-other-keyword', 1786701600600)
                """
            )
        )

    crawler = object.__new__(module.PlatformCrawler)
    crawler._create_evidence_engine = lambda: engine

    counts = crawler._count_historical_evidence("zhihu", ["灏忕背姹借溅"])

    assert counts == {"notes_count": 2, "comments_count": 2}


def test_run_crawler_reports_database_verified_evidence_counts(monkeypatch, tmp_path):
    module = _platform_crawler_module()
    crawler = object.__new__(module.PlatformCrawler)
    crawler.mediacrawler_path = tmp_path
    crawler.supported_platforms = ["zhihu"]
    crawler.crawl_stats = {}
    crawler.configure_mediacrawler_db = lambda: True
    crawler.create_base_config = lambda *args, **kwargs: True
    crawler._get_platform_log_path = lambda platform: tmp_path / f"{platform}.log"
    crawler._get_platform_timeout_sec = lambda: 10
    crawler._count_crawl_evidence = lambda *args, **kwargs: {
        "notes_count": 5,
        "comments_count": 100,
    }
    monkeypatch.setattr(
        module,
        "_run_platform_process",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )

    result = crawler.run_crawler(
        "zhihu",
        ["小米汽车"],
        login_type="qrcode",
        max_notes=5,
    )

    assert result["success"] is True
    assert result["notes_count"] == 5
    assert result["comments_count"] == 100
    assert result["evidence_available"] is True


def test_run_crawler_reports_historical_hits_without_promoting_failed_run(monkeypatch, tmp_path):
    module = _platform_crawler_module()
    crawler = object.__new__(module.PlatformCrawler)
    crawler.mediacrawler_path = tmp_path
    crawler.supported_platforms = ["zhihu"]
    crawler.crawl_stats = {}
    crawler.configure_mediacrawler_db = lambda: True
    crawler.create_base_config = lambda *args, **kwargs: True
    crawler._get_platform_log_path = lambda platform: tmp_path / f"{platform}.log"
    crawler._get_platform_timeout_sec = lambda: 10
    crawler._count_crawl_evidence = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("current-run evidence must not be counted after failed crawl")
    )
    crawler._count_historical_evidence = lambda *args, **kwargs: {
        "notes_count": 7,
        "comments_count": 11,
    }
    monkeypatch.setattr(
        module,
        "_run_platform_process",
        lambda *args, **kwargs: SimpleNamespace(returncode=1),
    )

    result = crawler.run_crawler(
        "zhihu",
        ["灏忕背姹借溅"],
        login_type="qrcode",
        max_notes=5,
    )

    assert result["success"] is False
    assert result["notes_count"] == 0
    assert result["comments_count"] == 0
    assert result["evidence_available"] is False
    assert result["historical_hits"] == {
        "notes_count": 7,
        "comments_count": 11,
        "total": 18,
    }


def test_multi_platform_summary_keeps_platform_window(monkeypatch):
    module = _platform_crawler_module()
    crawler = object.__new__(module.PlatformCrawler)
    crawler.crawl_stats = {}
    monkeypatch.setattr(
        crawler,
        "run_crawler",
        lambda *args, **kwargs: {
            "success": True,
            "notes_count": 1,
            "comments_count": 2,
            "start_time": "2026-08-17T10:00:00.100000",
            "end_time": "2026-08-17T10:00:02.200000",
        },
    )

    result = crawler.run_multi_platform_crawl_by_keywords(
        ["小米汽车"],
        ["zhihu"],
        login_type="cookie",
        max_notes_per_keyword=1,
    )

    assert result["platform_summary"]["zhihu"]["start_time"] == (
        "2026-08-17T10:00:00.100000"
    )
    assert result["platform_summary"]["zhihu"]["end_time"] == (
        "2026-08-17T10:00:02.200000"
    )


def test_multi_platform_summary_aggregates_historical_hits_without_promoting_success(monkeypatch):
    module = _platform_crawler_module()
    crawler = object.__new__(module.PlatformCrawler)
    crawler.crawl_stats = {}
    monkeypatch.setattr(
        crawler,
        "run_crawler",
        lambda *args, **kwargs: {
            "success": False,
            "notes_count": 0,
            "comments_count": 0,
            "evidence_available": False,
            "historical_hits": {
                "notes_count": 4,
                "comments_count": 9,
                "total": 13,
            },
            "error": "browser closed before write-store phase",
        },
    )

    result = crawler.run_multi_platform_crawl_by_keywords(
        ["灏忕背姹借溅"],
        ["zhihu"],
        login_type="cookie",
        max_notes_per_keyword=1,
    )

    assert result["successful_tasks"] == 0
    assert result["failed_tasks"] == 1
    assert result["total_notes"] == 0
    assert result["total_comments"] == 0
    assert result["historical_hits"]["total_notes"] == 4
    assert result["historical_hits"]["total_comments"] == 9
    assert result["historical_hits"]["platform_summary"]["zhihu"] == {
        "notes_count": 4,
        "comments_count": 9,
        "total": 13,
    }
