from types import SimpleNamespace

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.state.state import Research
from InsightEngine.tools.search import DBResponse, MediaCrawlerDB, QueryResult


def test_query_result_legacy_constructor_defaults_structured_text_fields():
    result = QueryResult("zhihu", "content", "兼容展示文本", "旧作者")

    assert result.title == ""
    assert result.content == ""
    assert result.title_or_content == "兼容展示文本"
    assert result.author_nickname == "旧作者"


def test_table_text_extraction_keeps_title_and_all_unique_body_fields():
    title, content, display = MediaCrawlerDB._extract_table_text(
        {
            "title": "瑞幸七夕新品",
            "desc": "饮品口味与包装介绍",
            "content_text": "消费者反馈正文",
            "source_keyword": "瑞幸 新品 反馈",
        },
        "zhihu_content",
    )

    assert title == "瑞幸七夕新品"
    assert content == "饮品口味与包装介绍\n消费者反馈正文"
    assert display == "瑞幸七夕新品"
    assert "source_keyword" not in content
    assert "瑞幸 新品 反馈" not in content


def test_table_text_extraction_deduplicates_body_and_falls_back_to_title():
    title, content, display = MediaCrawlerDB._extract_table_text(
        {"title": "只有标题", "desc": "", "content_text": None},
        "zhihu_content",
    )

    assert (title, content, display) == ("只有标题", "只有标题", "只有标题")

    _, xhs_content, _ = MediaCrawlerDB._extract_table_text(
        {"title": "联名新品", "desc": "同一正文", "tag_list": "同一正文"},
        "xhs_note",
    )
    assert xhs_content == "同一正文"


def _db_with_zhihu_row():
    row = {
        "id": 1,
        "title": "瑞幸七夕新品标题",
        "desc": "新品描述",
        "content_text": "消费者评价正文",
        "source_keyword": "瑞幸 新品",
        "content_url": "https://www.zhihu.com/question/1/answer/2",
        "created_time": 1787500000,
        "user_nickname": "用户甲",
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: set(row) if table == "zhihu_content" else set()
    captured = []

    def execute(query, params=None):
        captured.append((query, params))
        if "FROM `zhihu_content`" in query or 'FROM "zhihu_content"' in query:
            return [row]
        return []

    db._execute_query = execute
    return db, captured


@pytest.mark.parametrize(
    ("method_name", "kwargs"),
    [
        ("search_topic_globally", {"topic": "瑞幸", "limit_per_table": 2}),
        (
            "search_topic_by_date",
            {
                "topic": "瑞幸",
                "start_date": "2026-08-01",
                "end_date": "2026-08-24",
                "limit_per_table": 2,
            },
        ),
        (
            "search_topic_on_platform",
            {"platform": "zhihu", "topic": "瑞幸", "limit": 2},
        ),
    ],
)
def test_non_realtime_searches_preserve_title_and_complete_body(method_name, kwargs):
    db, _ = _db_with_zhihu_row()

    response = getattr(db, method_name)(**kwargs)
    result = next(item for item in response.results if item.source_table == "zhihu_content")

    assert result.title == "瑞幸七夕新品标题"
    assert result.content == "新品描述\n消费者评价正文"
    assert result.title_or_content == "瑞幸七夕新品标题"
    assert "瑞幸 新品" not in result.content


def test_global_search_omits_missing_optional_topic_columns():
    db, captured = _db_with_zhihu_row()
    db._get_table_columns = lambda table: (
        {"id", "title", "content_text", "source_keyword"}
        if table == "zhihu_content"
        else set()
    )

    db.search_topic_globally("瑞幸", limit_per_table=2)

    query = next(sql for sql, _ in captured if "zhihu_content" in sql)
    assert "`content_text` LIKE" in query or '"content_text" LIKE' in query
    assert "`desc` LIKE" not in query
    assert '"desc" LIKE' not in query


def test_hot_content_projects_and_preserves_title_and_body_columns():
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: set()
    captured = {}

    def execute(query, params=None):
        captured["query"] = query
        return [{
            "p": "xhs",
            "t": "note",
            "title": "瑞幸联名新品",
            "content_primary": "用户评价正文",
            "content_secondary": "七夕 联名",
            "author": "用户乙",
            "url": "https://www.xiaohongshu.com/explore/1",
            "ts": 1787500000000,
            "hotness_score": 12.0,
            "source_keyword": "瑞幸 新品",
            "tbl": "xhs_note",
        }]

    db._execute_query = execute
    response = db.search_hot_content(limit=1)
    result = response.results[0]

    assert "content_primary" in captured["query"]
    assert "content_secondary" in captured["query"]
    assert result.title == "瑞幸联名新品"
    assert result.content == "用户评价正文\n七夕 联名"
    assert result.title_or_content == "瑞幸联名新品"


def test_comment_search_stores_comment_as_body_without_fake_title():
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: {
        "content", "nickname", "create_time", "like_count"
    }
    db._execute_query = lambda query, params=None: [{
        "platform": "weibo",
        "content": "这次联名口味清爽",
        "author": "用户丙",
        "ts": "2026-08-20 12:00:00",
        "likes": "3",
        "source_table": "weibo_note_comment",
    }]

    result = db.get_comments_for_topic("瑞幸", limit=1).results[0]

    assert result.title == ""
    assert result.content == "这次联名口味清爽"
    assert result.title_or_content == "这次联名口味清爽"
