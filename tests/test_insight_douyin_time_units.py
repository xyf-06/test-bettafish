from datetime import datetime, timedelta

import InsightEngine.tools.search as search_module
from InsightEngine.tools.search import MediaCrawlerDB


def _capturing_db(columns_by_table=None, execute_impl=None):
    db = object.__new__(MediaCrawlerDB)
    captured = []
    columns_by_table = columns_by_table or {}

    db._get_table_columns = lambda table: columns_by_table.get(table, set())

    def execute(query, params=None):
        captured.append((query, params))
        if execute_impl:
            return execute_impl(query, params)
        return []

    db._execute_query = execute
    db._captured = captured
    return db


def test_douyin_hot_content_uses_seconds_without_changing_ms_platforms(monkeypatch):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 8, 18, 12, 0, 0)

    monkeypatch.setattr(search_module, "datetime", FixedDatetime)
    db = _capturing_db()

    db.search_hot_content(time_period="week", limit=3)

    _, params = db._captured[0]
    start = datetime(2026, 8, 11, 12, 0, 0)
    assert params[1] == str(int(start.timestamp()))
    assert params[3] == str(int(start.timestamp() * 1000))
    assert params[4] == str(int(start.timestamp() * 1000))


def test_douyin_date_search_uses_seconds_without_changing_ms_platforms():
    db = _capturing_db()

    db.search_topic_by_date(
        topic="星巴克",
        start_date="2026-08-11",
        end_date="2026-08-18",
        limit_per_table=1,
    )

    expected_start = int(datetime(2026, 8, 11).timestamp())
    expected_end = int((datetime(2026, 8, 18) + timedelta(days=1)).timestamp())
    douyin_params = next(
        params for query, params in db._captured if "`douyin_aweme`" in query
    )
    xhs_params = next(params for query, params in db._captured if "`xhs_note`" in query)
    kuaishou_params = next(
        params for query, params in db._captured if "`kuaishou_video`" in query
    )

    assert douyin_params["start_time"] == expected_start
    assert douyin_params["end_time"] == expected_end
    assert xhs_params["start_time"] == expected_start * 1000
    assert xhs_params["end_time"] == expected_end * 1000
    assert kuaishou_params["start_time"] == expected_start * 1000
    assert kuaishou_params["end_time"] == expected_end * 1000


def test_douyin_platform_search_uses_seconds():
    db = _capturing_db()

    db.search_topic_on_platform(
        platform="douyin",
        topic="星巴克",
        start_date="2026-08-11",
        end_date="2026-08-18",
        limit=1,
    )

    _, params = db._captured[0]
    assert params[3] == int(datetime(2026, 8, 11).timestamp())
    assert params[4] == int((datetime(2026, 8, 18) + timedelta(days=1)).timestamp())


def test_douyin_realtime_publication_filter_uses_seconds_for_parent_and_comments():
    columns = {
        "douyin_aweme": {
            "aweme_id",
            "title",
            "desc",
            "source_keyword",
            "aweme_url",
            "create_time",
            "last_modify_ts",
        },
        "douyin_aweme_comment": {
            "aweme_id",
            "content",
            "create_time",
            "last_modify_ts",
        },
    }

    def execute_impl(query, params):
        if "`douyin_aweme`" in query:
            return [
                {
                    "id": 1,
                    "aweme_id": "aweme-1",
                    "title": "星巴克新品",
                    "desc": "",
                    "source_keyword": "星巴克",
                    "aweme_url": "https://www.douyin.com/video/1",
                    "create_time": int(datetime(2026, 8, 12).timestamp()),
                    "last_modify_ts": int(datetime(2026, 8, 18, 1).timestamp() * 1000),
                }
            ]
        return []

    db = _capturing_db(columns, execute_impl)

    db.search_topic_realtime(
        topic="星巴克",
        crawl_started_at="2026-08-18T00:00:00",
        crawl_finished_at="2026-08-18T02:00:00",
        crawl_keywords=["星巴克"],
        platforms=["dy"],
        publication_start_date="2026-08-11",
        publication_end_date="2026-08-18",
        limit_per_table=10,
    )

    expected_start = int(datetime(2026, 8, 11).timestamp())
    expected_end = int((datetime(2026, 8, 18) + timedelta(days=1)).timestamp())
    _, parent_params = db._captured[0]
    _, comment_params = db._captured[1]

    assert parent_params["publication_start"] == expected_start
    assert parent_params["publication_end"] == expected_end
    assert comment_params["comment_publication_start"] == expected_start
    assert comment_params["comment_publication_end"] == expected_end
