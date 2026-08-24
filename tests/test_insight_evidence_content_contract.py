from types import SimpleNamespace

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.state.state import Research, State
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


class RecordingSummaryNode:
    def __init__(self):
        self.calls = []

    def mutate_state(self, input_data, state, paragraph_index, **kwargs):
        self.calls.append(input_data)
        state.paragraphs[paragraph_index].research.latest_summary = (
            "用户评价正文提到甜度偏高。[S1]"
        )
        return state


class FixedSearchNode:
    def run(self, input_data, **kwargs):
        return {
            "search_query": "瑞幸 新品",
            "search_tool": "search_topic_globally",
            "reasoning": "围绕主题补充证据",
        }


def _agent_for_summary_mapping():
    agent = object.__new__(DeepSearchAgent)
    agent.state = State(query="瑞幸新品反馈")
    agent.state.add_paragraph("新品反馈", "分析用户原始反馈")
    agent.config = SimpleNamespace(
        MAX_REFLECTIONS=1,
        DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE=2,
        DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE=2,
        DEFAULT_GET_COMMENTS_FOR_TOPIC_LIMIT=2,
        DEFAULT_SEARCH_TOPIC_ON_PLATFORM_LIMIT=2,
        DEFAULT_SEARCH_HOT_CONTENT_LIMIT=2,
        MAX_SEARCH_RESULTS_FOR_LLM=0,
        MAX_CONTENT_LENGTH=1000,
    )
    agent.first_search_node = FixedSearchNode()
    agent.reflection_node = FixedSearchNode()
    agent.first_summary_node = RecordingSummaryNode()
    agent.reflection_summary_node = RecordingSummaryNode()
    result = QueryResult(
        platform="xhs",
        content_type="note",
        title_or_content="瑞幸七夕新品",
        title="瑞幸七夕新品",
        content="用户评价正文提到甜度偏高",
        source_keyword="瑞幸 新品",
        source_table="xhs_note",
    )
    agent.execute_search_tool = lambda *args, **kwargs: DBResponse(
        tool_name="search_topic_globally",
        parameters={},
        results=[result],
        results_count=1,
    )
    return agent


def test_initial_and_reflection_summaries_receive_complete_body():
    agent = _agent_for_summary_mapping()

    agent._initial_search_and_summary(0)
    agent._reflection_loop(0)

    first_evidence = agent.first_summary_node.calls[0]["evidence_sources"][0]
    reflection_evidence = agent.reflection_summary_node.calls[0]["evidence_sources"][0]
    assert first_evidence["title"] == "瑞幸七夕新品"
    assert first_evidence["content"] == "用户评价正文提到甜度偏高"
    assert "raw_content" not in first_evidence
    assert reflection_evidence["content"] == "用户评价正文提到甜度偏高"


def test_search_state_json_round_trip_keeps_complete_body():
    research = Research()
    research.add_search_results(
        "瑞幸",
        [{"title": "联名新品", "content": "完整消费者评价正文"}],
    )

    restored = Research.from_dict(research.to_dict())

    assert restored.search_history[0].title == "联名新品"
    assert restored.search_history[0].content == "完整消费者评价正文"


def test_sentiment_analysis_prefers_complete_body_over_display_text():
    captured = {}

    class SentimentAnalyzer:
        is_initialized = True
        is_disabled = False

        def analyze_query_results(self, query_results, text_field, min_confidence):
            captured["query_results"] = query_results
            captured["text_field"] = text_field
            return {"sentiment_analysis": {"total_analyzed": 1}}

    agent = object.__new__(DeepSearchAgent)
    agent.sentiment_analyzer = SentimentAnalyzer()
    result = QueryResult(
        platform="xhs",
        content_type="note",
        title_or_content="联名新品",
        title="联名新品",
        content="用户评价正文称甜度偏高",
    )

    analysis = agent._perform_sentiment_analysis([result])

    assert analysis == {"total_analyzed": 1}
    assert captured["text_field"] == "content"
    assert captured["query_results"][0]["content"] == "用户评价正文称甜度偏高"
