from datetime import datetime

import pytest

from InsightEngine.tools.search import MediaCrawlerDB
from InsightEngine.agent import DeepSearchAgent
from InsightEngine.tools.search import QueryResult


@pytest.mark.parametrize(
    ("table", "field", "value"),
    [
        ("bilibili_video", "video_id", "BV1"),
        ("douyin_aweme", "aweme_id", "dy-1"),
        ("kuaishou_video", "video_id", "ks-1"),
        ("weibo_note", "note_id", "wb-1"),
        ("xhs_note", "note_id", "xhs-1"),
        ("zhihu_content", "content_id", "zh-1"),
        ("tieba_note", "note_id", "tb-1"),
        ("daily_news", "news_id", "news-1"),
        ("weibo_note_comment", "comment_id", "comment-1"),
    ],
)
def test_table_source_identity_uses_platform_native_id(table, field, value):
    assert MediaCrawlerDB._extract_source_id({field: value}, table) == value
    assert MediaCrawlerDB._extract_source_id({"id": 99}, table) == ""


def _single_table_db(table, columns, row):
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda candidate: columns if candidate == table else set()

    def execute(query, params=None):
        if f"`{table}`" in query or f'"{table}"' in query:
            return [dict(row)]
        return []

    db._execute_query = execute
    return db


@pytest.mark.parametrize("method", ["global", "date", "platform"])
def test_standard_search_paths_populate_source_id(method):
    row = {
        "id": 1,
        "note_id": "wb-native-1",
        "content": "星巴克新品用户反馈很好喝",
        "note_url": "https://weibo.test/1",
        "create_date_time": "2026-08-08 10:00:00",
        "source_keyword": "星巴克",
    }
    columns = set(row)
    db = _single_table_db("weibo_note", columns, row)

    if method == "global":
        response = db.search_topic_globally("星巴克", limit_per_table=1)
    elif method == "date":
        response = db.search_topic_by_date(
            "星巴克", "2026-08-01", "2026-08-31", limit_per_table=1
        )
    else:
        response = db.search_topic_on_platform("weibo", "星巴克", limit=1)

    result = next(item for item in response.results if item.source_table == "weibo_note")
    assert result.source_id == "wb-native-1"


def test_realtime_parent_and_comment_keep_distinct_native_ids():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
        "weibo_note_comment": {
            "comment_id", "note_id", "content", "create_date_time", "last_modify_ts",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())

    def execute(query, params=None):
        if "FROM `weibo_note`" in query:
            return [{
                "id": 1,
                "note_id": "wb-native-1",
                "content": "星巴克发布新品",
                "note_url": "https://weibo.test/1",
                "create_date_time": "2026-08-08 10:00:00",
                "last_modify_ts": 1786154400000,
                "source_keyword": "星巴克",
            }]
        if "FROM `weibo_note_comment`" in query:
            return [{
                "id": 2,
                "comment_id": "wb-comment-1",
                "note_id": "wb-native-1",
                "content": "很好喝",
                "create_date_time": "2026-08-08 10:10:00",
                "last_modify_ts": 1786155000000,
            }]
        return []

    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="星巴克",
        crawl_started_at="2026-08-08T09:59:00",
        crawl_finished_at="2026-08-08T10:20:00",
        crawl_keywords=["星巴克"],
        platforms=["wb"],
    )

    parent = next(item for item in response.results if item.content_type == "note")
    comment = next(item for item in response.results if item.content_type == "comment")
    assert parent.source_id == "wb-native-1"
    assert comment.source_id == "wb-comment-1"
    assert comment.parent_source_id == "wb-native-1"
    assert comment.parent_source_table == "weibo_note"
    assert comment.parent_subject_verified is True


def test_realtime_comment_cannot_bind_to_a_parent_not_selected_in_this_run():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
        "weibo_note_comment": {
            "comment_id", "note_id", "content", "create_date_time",
            "last_modify_ts",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())

    def execute(query, params=None):
        if "FROM `weibo_note`" in query:
            return [{
                "id": 1,
                "note_id": "parent-1",
                "content": "iPhone17 信号体验",
                "note_url": "https://weibo.test/parent-1",
                "create_date_time": "2026-08-20 10:00:00",
                "last_modify_ts": 1787191200000,
                "source_keyword": "iPhone17",
            }]
        if "FROM `weibo_note_comment`" in query:
            return [{
                "id": 2,
                "comment_id": "comment-2",
                "note_id": "different-parent",
                "content": "信号差",
                "create_date_time": "2026-08-20 10:10:00",
                "last_modify_ts": 1787191800000,
            }]
        return []

    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="iPhone17",
        crawl_started_at="2026-08-20T09:59:00",
        crawl_finished_at="2026-08-20T10:20:00",
        crawl_keywords=("iPhone17",),
        platforms=("wb",),
    )

    assert [item.content_type for item in response.results] == ["note"]
    assert response.parameters["parent_verified_comments"] == 0


def test_comment_union_projects_and_populates_native_comment_id():
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: {
        "comment_id", "content", "nickname", "create_time", "like_count"
    }
    captured = []

    def execute(query, params=None):
        captured.append(query)
        return [{
            "platform": "weibo",
            "content": "星巴克新品偏甜",
            "author": "用户甲",
            "ts": datetime(2026, 8, 8, 10, 0),
            "likes": 1,
            "source_table": "weibo_note_comment",
            "source_id": "comment-native-1",
        }]

    db._execute_query = execute
    response = db.get_comments_for_topic("星巴克", limit=1)

    assert "comment_id" in captured[0]
    assert response.results[0].source_id == "comment-native-1"


def test_hot_search_projects_and_populates_native_source_id():
    db = object.__new__(MediaCrawlerDB)
    id_fields = {
        "bilibili_video": "video_id",
        "douyin_aweme": "aweme_id",
        "weibo_note": "note_id",
        "xhs_note": "note_id",
        "kuaishou_video": "video_id",
        "zhihu_content": "content_id",
    }
    db._get_table_columns = lambda table: {
        id_fields[table], "title", "desc", "content", "source_keyword"
    }
    captured = []

    def execute(query, params=None):
        captured.append(query)
        return [{
            "p": "weibo",
            "t": "note",
            "title": None,
            "content_primary": "星巴克新品反馈",
            "content_secondary": None,
            "author": "用户甲",
            "url": "https://weibo.test/1",
            "ts": "2026-08-08 10:00:00",
            "hotness_score": 1,
            "source_keyword": "星巴克",
            "tbl": "weibo_note",
            "source_id": "wb-native-1",
        }]

    db._execute_query = execute
    response = db.search_hot_content("week", limit=1)

    assert "AS source_id" in captured[0]
    assert response.results[0].source_id == "wb-native-1"


def test_agent_dedup_keeps_distinct_comments_that_share_parent_url():
    agent = object.__new__(DeepSearchAgent)
    comments = [
        QueryResult(
            platform="weibo",
            source_table="weibo_note_comment",
            content_type="comment",
            source_id="comment-1",
            title_or_content="很好喝",
            content="很好喝",
            url="https://weibo.test/parent-1",
        ),
        QueryResult(
            platform="weibo",
            source_table="weibo_note_comment",
            content_type="comment",
            source_id="comment-2",
            title_or_content="口味偏甜",
            content="口味偏甜",
            url="https://weibo.test/parent-1",
        ),
    ]

    assert agent._deduplicate_results(comments) == comments


def test_agent_dedup_reuses_one_record_for_same_native_source_id():
    agent = object.__new__(DeepSearchAgent)
    first = QueryResult(
        platform="weibo",
        source_table="weibo_note_comment",
        content_type="comment",
        source_id="comment-1",
        title_or_content="很好喝",
        content="很好喝",
    )
    duplicate = QueryResult(
        platform="weibo",
        source_table="weibo_note_comment",
        content_type="comment",
        source_id="comment-1",
        title_or_content="很好喝",
        content="很好喝",
    )

    assert agent._deduplicate_results([first, duplicate]) == [first]


def test_agent_dedup_legacy_comments_use_body_instead_of_shared_parent_url():
    agent = object.__new__(DeepSearchAgent)
    comments = [
        QueryResult(
            platform="weibo",
            source_table="weibo_note_comment",
            content_type="comment",
            title_or_content=content,
            content=content,
            url="https://weibo.test/parent-1",
        )
        for content in ("很好喝", "口味偏甜")
    ]

    assert agent._deduplicate_results(comments) == comments
