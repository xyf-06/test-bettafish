import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.tools.search import DBResponse, MediaCrawlerDB, QueryResult
from InsightEngine.utils.evidence_guard import EvidenceGuardError
from InsightEngine.utils.mindspider_prefetch import (
    MindSpiderPrefetchConfig,
    RealtimePrefetchError,
    _extract_platform_window,
    run_mindspider_prefetch,
)
from InsightEngine.utils.query_contract import QueryContract


def _db(columns_by_table):
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns_by_table.get(table, set())
    captured = []

    def execute(query, params=None):
        captured.append((query, params))
        return []

    db._execute_query = execute
    db._captured = captured
    return db


def test_realtime_parent_sql_requires_window_and_source_keyword_with_and():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
        "weibo_note_comment": {"note_id", "last_modify_ts", "content", "create_date_time"},
    }
    db = _db(columns)

    response = db.search_topic_realtime(
        topic="\u5c0f\u7c73\u6c7d\u8f66",
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=["\u5c0f\u7c73\u6c7d\u8f66", "\u5c0f\u7c73SU7 \u53cd\u9988"],
        platforms=["wb"],
    )

    assert response.error_message is None
    parent_query, parent_params = db._captured[0]
    assert "last_modify_ts" in parent_query
    assert "source_keyword" in parent_query
    assert "AND" in parent_query
    metadata_clause = parent_query.split(") AND (", 1)[0]
    assert " OR " not in metadata_clause
    assert parent_params["window_start"] == 1786701600123
    assert parent_params["window_end"] == 1786701602456


def test_realtime_parent_sql_keeps_provenance_out_of_body_or_clause():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }
    db = _db(columns)

    db.search_topic_realtime(
        topic="iPhone17",
        topic_aliases=("iPhone 17", "iPhone-17"),
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=("iPhone17", "iPhone17 反馈"),
        platforms=("wb",),
    )

    parent_query, params = db._captured[0]
    metadata_sql, body_sql = parent_query.split(") AND (", 1)
    assert "`source_keyword` IN" in metadata_sql
    assert "source_keyword" not in body_sql
    assert "`content` LIKE :topic_0" in body_sql
    assert "`content` LIKE :topic_1" in body_sql
    assert "`content` LIKE :topic_2" in body_sql
    assert params["topic_0"] == "%iPhone17%"
    assert params["topic_1"] == "%iPhone 17%"
    assert params["topic_2"] == "%iPhone-17%"


def test_realtime_rejects_keyword_only_parent_even_if_database_stub_returns_it():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())
    db._execute_query = lambda query, params=None: [{
        "id": 1,
        "note_id": "wb-noise-1",
        "content": "适合学习的爵士背景音乐",
        "note_url": "https://weibo.test/noise",
        "create_date_time": "2026-08-14 10:00:01",
        "last_modify_ts": 1786701601000,
        "source_keyword": "iPhone17",
    }]

    response = db.search_topic_realtime(
        topic="iPhone17",
        topic_aliases=("iPhone 17", "iPhone-17"),
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=("iPhone17",),
        platforms=("wb",),
    )

    assert response.results == []
    assert response.parameters["raw_database_results"] == 1
    assert response.parameters["body_topic_matches"] == 0
    assert response.parameters["keyword_only_hit_dropped"] == 1


def test_one_platform_failure_does_not_discard_other_verified_results():
    db = object.__new__(MediaCrawlerDB)
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }

    def get_columns(table):
        if table == "xhs_note":
            raise RuntimeError("xhs unavailable")
        return columns.get(table, set())

    def execute(query, params=None):
        if "FROM `weibo_note`" in query:
            return [{
                "id": 1,
                "note_id": "wb-1",
                "content": "iPhone17 信号体验",
                "note_url": "https://weibo.test/1",
                "create_date_time": "2026-08-14 10:00:01",
                "last_modify_ts": 1786701601000,
                "source_keyword": "iPhone17",
            }]
        return []

    db._get_table_columns = get_columns
    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="iPhone17",
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=("iPhone17",),
        platforms=("xhs", "wb"),
    )

    assert [item.source_id for item in response.results] == ["wb-1"]
    assert any(
        "xhs parent" in item
        for item in response.parameters["realtime_errors"]
    )


def test_realtime_parent_sql_uses_platform_specific_window():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }
    db = _db(columns)

    db.search_topic_realtime(
        topic="小米汽车",
        crawl_started_at="2026-08-14T10:00:00.000Z",
        crawl_finished_at="2026-08-14T10:00:02.000Z",
        crawl_keywords=["小米汽车"],
        platforms=["wb"],
        platform_windows={
            "wb": {
                "crawl_started_at": "2026-08-14T10:05:00.000Z",
                "crawl_finished_at": "2026-08-14T10:05:02.000Z",
            }
        },
    )

    _, parent_params = db._captured[0]
    assert parent_params["window_start"] == int(
        datetime.fromisoformat("2026-08-14T10:05:00+00:00").timestamp() * 1000
    )
    assert parent_params["window_end"] == int(
        datetime.fromisoformat("2026-08-14T10:05:02+00:00").timestamp() * 1000
    )


def test_prefetch_extracts_platform_window_from_crawler_summary():
    parsed = {
        "crawl_results": {
            "platform_summary": {
                "zhihu": {
                    "start_time": "2026-08-17T10:37:48.105000",
                    "end_time": "2026-08-17T10:39:12.456000",
                }
            }
        }
    }

    assert _extract_platform_window(parsed, "zhihu") == {
        "crawl_started_at": "2026-08-17T10:37:48.105000",
        "crawl_finished_at": "2026-08-17T10:39:12.456000",
    }


def test_realtime_skips_parent_table_missing_either_provenance_field():
    columns = {
        "weibo_note": {"note_id", "content", "note_url", "last_modify_ts"},
    }
    db = _db(columns)

    response = db.search_topic_realtime(
        topic="\u5c0f\u7c73\u6c7d\u8f66",
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=["\u5c0f\u7c73\u6c7d\u8f66"],
        platforms=["wb"],
    )

    assert response.results == []
    assert db._captured == []


def test_realtime_parent_sql_can_apply_publication_date_window_separately():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }
    db = _db(columns)

    db.search_topic_realtime(
        topic="\u5c0f\u7c73\u6c7d\u8f66",
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=["\u5c0f\u7c73\u6c7d\u8f66"],
        platforms=["wb"],
        publication_start_date="2025-08-01",
        publication_end_date="2025-08-31",
    )

    parent_query, parent_params = db._captured[0]
    assert "create_date_time" in parent_query
    assert parent_params["publication_start"] == "2025-08-01"
    assert parent_params["publication_end"] == "2025-09-01"


def test_realtime_comment_sql_applies_publication_date_window():
    columns = {
        "zhihu_content": {
            "content_id", "title", "content_url", "created_time",
            "last_modify_ts", "source_keyword",
        },
        "zhihu_comment": {
            "content_id", "content", "publish_time", "last_modify_ts",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())
    captured = []

    def execute(query, params=None):
        captured.append((query, params))
        if len(captured) == 1:
            return [
                {
                    "id": 1,
                    "content_id": "answer-1",
                    "title": "小米汽车体验",
                    "content_url": "https://www.zhihu.com/answer/1",
                    "created_time": 1780000000,
                    "last_modify_ts": 1786935000000,
                    "source_keyword": "小米汽车",
                }
            ]
        return []

    db._execute_query = execute

    db.search_topic_realtime(
        topic="小米汽车",
        crawl_started_at="2026-08-17T10:00:00",
        crawl_finished_at="2026-08-17T11:00:00",
        crawl_keywords=["小米汽车"],
        platforms=["zhihu"],
        publication_start_date="2025-08-17",
        publication_end_date="2026-08-17",
    )

    comment_query, comment_params = captured[1]
    assert "`publish_time` >= :comment_publication_start" in comment_query
    assert "`publish_time` < :comment_publication_end" in comment_query
    assert comment_params["comment_publication_start"] == int(
        datetime(2025, 8, 17).timestamp()
    )
    assert comment_params["comment_publication_end"] == int(
        datetime(2026, 8, 18).timestamp()
    )


@pytest.mark.parametrize(
    ("date_range", "expected_key", "expected_value", "unexpected_key"),
    [
        (
            {"start": "2025-08-01"},
            "publication_start_date",
            "2025-08-01",
            "publication_end_date",
        ),
        (
            {"end": "2025-08-31"},
            "publication_end_date",
            "2025-08-31",
            "publication_start_date",
        ),
    ],
)
def test_agent_preserves_open_publication_date_range(
    date_range, expected_key, expected_value, unexpected_key
):
    agent = object.__new__(DeepSearchAgent)
    agent.query_contract = QueryContract.from_components(
        original_query="研究主题仅限 Acme汽车",
        topic="Acme汽车",
        date_range=date_range,
    )
    agent.state = SimpleNamespace(query=agent.query_contract.original_query)

    publication_range = agent._contract_publication_date_range()

    assert publication_range[expected_key] == expected_value
    assert unexpected_key not in publication_range


@pytest.mark.parametrize(
    ("publication_kwargs", "expected_param", "expected_value", "unexpected_param"),
    [
        (
            {"publication_start_date": "2025-08-01"},
            "publication_start",
            "2025-08-01",
            "publication_end",
        ),
        (
            {"publication_end_date": "2025-08-31"},
            "publication_end",
            "2025-09-01",
            "publication_start",
        ),
    ],
)
def test_realtime_parent_sql_applies_open_publication_date_range(
    publication_kwargs, expected_param, expected_value, unexpected_param
):
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }
    db = _db(columns)

    db.search_topic_realtime(
        topic="小米汽车",
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=["小米汽车"],
        platforms=["wb"],
        **publication_kwargs,
    )

    parent_query, parent_params = db._captured[0]
    assert "create_date_time" in parent_query
    assert parent_params[expected_param] == expected_value
    assert unexpected_param not in parent_params


def test_agent_prefetch_uses_contract_aliases_and_platforms(tmp_path):
    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace()
    contract = QueryContract.from_components(
        original_query="研究主题仅限 Acme汽车，覆盖 RoadRunner X",
        topic="Acme汽车",
        topic_aliases=("RoadRunner X",),
        facets=("反馈",),
        platforms=("zhihu",),
    )
    agent.query_contract = contract
    configured = MindSpiderPrefetchConfig(
        platforms=["wb"],
        max_notes_per_platform=1,
        login_type="cookie",
        timeout_sec=1,
        project_root=Path(tmp_path),
    )

    with patch(
        "InsightEngine.agent.build_config_from_settings",
        return_value=configured,
    ), patch(
        "InsightEngine.agent.run_mindspider_prefetch",
        return_value={"enabled": True, "success": True},
    ) as run_prefetch:
        agent._run_realtime_prefetch(contract)

    args, kwargs = run_prefetch.call_args
    assert args[0] == contract.topic
    assert args[1].platforms == ["zhihu"]
    assert kwargs["query_contract"] is contract
    assert kwargs["topic_aliases"] == contract.topic_aliases
    assert kwargs["facets"] == contract.facets


def test_agent_passes_contract_aliases_to_realtime_database_search():
    captured = {}

    class SearchAgency:
        def search_topic_realtime(self, **kwargs):
            captured.update(kwargs)
            return DBResponse("search_topic_realtime", kwargs)

    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(
        DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE=10,
        ENABLE_SENTIMENT_ANALYSIS=False,
    )
    agent.query_contract = QueryContract.from_components(
        original_query="分析iPhone17的大众反馈情况",
        topic="iPhone17",
        topic_aliases=("iPhone 17", "iPhone-17"),
        facets=("反馈",),
    )
    agent.state = SimpleNamespace(query=agent.query_contract.original_query)
    agent.search_agency = SearchAgency()

    agent.execute_search_tool(
        "search_topic_realtime",
        "iPhone17 反馈",
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=("iPhone17",),
        platforms=("wb",),
    )

    assert captured["topic"] == "iPhone17"
    assert captured["topic_aliases"] == ("iPhone 17", "iPhone-17")


def test_agent_records_keyword_only_topic_filter_diagnostics():
    agent = object.__new__(DeepSearchAgent)
    response = DBResponse(
        "search_topic_realtime",
        {"crawl_keywords": ["iPhone17"]},
        results=[
            QueryResult(
                platform="weibo",
                content_type="note",
                title_or_content="爵士乐收藏",
                content="适合学习的背景音乐",
                source_keyword="iPhone17",
            )
        ],
        results_count=1,
    )
    contract = {
        "topic": "iPhone17",
        "topic_aliases": ["iPhone 17", "iPhone-17"],
        "facets": ["反馈"],
        "original_query": "分析iPhone17的大众反馈情况",
    }

    filtered = agent._filter_search_response_by_topic(
        response, contract, "iPhone17 反馈"
    )

    assert filtered.results == []
    assert filtered.parameters["keyword_only_hit_dropped"] == 1
    assert filtered.parameters["body_topic_matches"] == 0


def test_realtime_context_preserves_platform_windows():
    agent = object.__new__(DeepSearchAgent)
    agent.state = SimpleNamespace(
        realtime_prefetch={
            "enabled": True,
            "success": True,
            "started_at": "2026-08-17T10:00:00.000",
            "finished_at": "2026-08-17T10:10:00.000",
            "keywords": ["小米汽车"],
            "successful_platforms": ["zhihu"],
            "platform_windows": {
                "zhihu": {
                    "crawl_started_at": "2026-08-17T10:03:00.000",
                    "crawl_finished_at": "2026-08-17T10:04:00.000",
                }
            },
        }
    )
    agent._contract_publication_date_range = lambda: None

    context = agent._realtime_query_context()

    assert context["platform_windows"]["zhihu"]["crawl_started_at"] == (
        "2026-08-17T10:03:00.000"
    )


@pytest.mark.parametrize(
    "metadata",
    [
        {"enabled": True, "success": False, "error": "crawler failed"},
        {"enabled": True, "success": True, "platforms": ["wb"]},
    ],
)
def test_realtime_context_fails_closed_when_prefetch_is_unusable(metadata):
    agent = object.__new__(DeepSearchAgent)
    agent.state = SimpleNamespace(realtime_prefetch=metadata)

    with pytest.raises(RealtimePrefetchError):
        agent._realtime_query_context()


def test_failed_realtime_prefetch_cannot_reuse_historical_search_history():
    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(ENABLE_REALTIME_MINDS=True)
    agent.state = SimpleNamespace(
        realtime_prefetch={"enabled": True, "success": False},
        paragraphs=[
            SimpleNamespace(
                research=SimpleNamespace(search_history=[SimpleNamespace()])
            )
        ],
    )
    agent._emit_progress = lambda *args, **kwargs: None

    with pytest.raises(EvidenceGuardError):
        agent._abort_realtime_report_without_evidence()


def test_historical_hits_do_not_satisfy_realtime_evidence_guard():
    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(ENABLE_REALTIME_MINDS=True)
    agent.state = SimpleNamespace(
        realtime_prefetch={
            "enabled": True,
            "success": True,
            "started_at": "2026-08-19T12:00:00.000",
            "finished_at": "2026-08-19T12:01:00.000",
            "keywords": ["灏忕背姹借溅"],
            "successful_platforms": ["zhihu"],
            "crawler_result": {
                "crawl_results": {
                    "total_notes": 0,
                    "total_comments": 0,
                    "historical_hits": {
                        "total_notes": 12,
                        "total_comments": 34,
                    },
                }
            },
        },
        paragraphs=[SimpleNamespace(research=SimpleNamespace(search_history=[]))],
    )
    agent._contract_publication_date_range = lambda: None
    agent._emit_progress = lambda *args, **kwargs: None

    with pytest.raises(EvidenceGuardError) as ctx:
        agent._abort_realtime_report_without_evidence()

    message = str(ctx.value)
    assert "MindSpider total_notes=0, total_comments=0" in message
    assert "historical_hits total_notes=12, total_comments=34" in message


def test_mindspider_prefetch_aggregates_historical_hits_without_promoting_success(
    monkeypatch, tmp_path
):
    child_payload = {
        "success": False,
        "crawl_results": {
            "total_tasks": 1,
            "successful_tasks": 0,
            "failed_tasks": 1,
            "total_notes": 0,
            "total_comments": 0,
            "historical_hits": {
                "total_notes": 12,
                "total_comments": 34,
                "platform_summary": {
                    "zhihu": {
                        "notes_count": 12,
                        "comments_count": 34,
                        "total": 46,
                    }
                },
            },
        },
    }

    def fake_run(*args, **kwargs):
        return SimpleNamespace(
            returncode=1,
            stdout=json.dumps(child_payload, ensure_ascii=False) + "\n",
            stderr="",
        )

    monkeypatch.setattr("InsightEngine.utils.mindspider_prefetch.subprocess.run", fake_run)

    metadata = run_mindspider_prefetch(
        "灏忕背姹借溅",
        MindSpiderPrefetchConfig(
            platforms=["zhihu"],
            max_notes_per_platform=1,
            login_type="cookie",
            timeout_sec=1,
            project_root=Path(tmp_path),
        ),
    )

    crawl_results = metadata["crawler_result"]["crawl_results"]
    assert metadata["success"] is False
    assert metadata["successful_platforms"] == []
    assert crawl_results["total_notes"] == 0
    assert crawl_results["total_comments"] == 0
    assert crawl_results["historical_hits"]["total_notes"] == 12
    assert crawl_results["historical_hits"]["total_comments"] == 34


def test_mindspider_prefetch_metadata_keeps_subsecond_timestamps(tmp_path):
    metadata = run_mindspider_prefetch(
        "小米汽车",
        MindSpiderPrefetchConfig(
            platforms=[],
            max_notes_per_platform=1,
            login_type="cookie",
            timeout_sec=1,
            project_root=Path(tmp_path),
        ),
    )

    assert len(metadata["started_at"].split(".", 1)[1].rstrip("Z")) >= 3
    assert len(metadata["finished_at"].split(".", 1)[1].rstrip("Z")) >= 3
