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
