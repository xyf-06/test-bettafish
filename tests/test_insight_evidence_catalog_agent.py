from types import SimpleNamespace

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.state import State
from InsightEngine.tools.search import QueryResult
from InsightEngine.utils.query_contract import QueryContract
from InsightEngine.utils.research_errors import CatalogIntegrityError


def evidence(index):
    return {
        "evidence_id": f"ev-{index}",
        "source_id": f"post-{index}",
        "title": f"星巴克八月新品反馈 {index}",
        "content": f"用户评价第 {index} 款新品拿铁口味很好喝。",
        "url": f"https://example.test/post/{index}",
        "platform": "wb",
        "source_table": "weibo_note",
        "content_type": "post",
        "source_keyword": "星巴克八月 新品",
        "author": "用户",
        "published_date": "2026-08-20",
    }


def make_agent():
    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(INSIGHT_EVIDENCE_CATALOG_MODE="global")
    agent.query_contract = QueryContract.from_components(
        original_query="分析星巴克八月新品内容以及大众反馈情况",
        topic="星巴克",
        topic_aliases=("Starbucks",),
        facets=("新品", "反馈"),
    )
    agent.state = State(query=agent.query_contract.original_query)
    return agent


class ExplodingLLM:
    def stream_invoke_to_string(self, *args, **kwargs):
        raise AssertionError("deterministic formatting must not call LLM")


class RuntimeFailingFormatter:
    def __init__(self):
        self.fallback_called = False

    def run(self, *args, **kwargs):
        raise RuntimeError("formatter crashed")

    def format_report_manually(self, *args, **kwargs):
        self.fallback_called = True
        return "unsafe fallback"


def test_three_rounds_and_two_paragraphs_reuse_eight_catalog_entries():
    agent = make_agent()
    first = agent.state.add_paragraph("新品全览", "新品事实与反馈")
    second = agent.state.add_paragraph("传播分析", "新品传播与反馈")
    rows = [evidence(index) for index in range(1, 9)]

    for round_index in range(3):
        agent._register_evidence_results(
            first, f"星巴克八月 新品 第{round_index}轮", rows
        )
    agent._register_evidence_results(second, "星巴克八月 反馈", rows)

    assert len(agent.state.evidence_catalog.entries) == 8
    first_research = agent.state.paragraphs[first].research
    second_research = agent.state.paragraphs[second].research
    assert len(first_research.search_history) == 8
    assert len(second_research.search_history) == 8
    assert len(first_research.evidence_refs) == 8
    assert second_research.evidence_refs == first_research.evidence_refs
    assert [
        source.source_id
        for source in agent.state.evidence_catalog.resolve(first_research.evidence_refs).sources
    ] == [f"S{index}" for index in range(1, 9)]


def test_duplicate_shape_emits_s1_to_s8_once_in_one_global_index():
    agent = make_agent()
    agent.report_formatting_node = ReportFormattingNode(ExplodingLLM())
    first = agent.state.add_paragraph("新品全览", "新品事实与反馈")
    second = agent.state.add_paragraph("传播分析", "新品传播与反馈")
    rows = [evidence(index) for index in range(1, 9)]

    for round_index in range(3):
        agent._register_evidence_results(
            first, f"星巴克八月 新品 第{round_index}轮", rows
        )
    agent._register_evidence_results(second, "星巴克八月 反馈", rows)
    summary = "\n".join(
        f"用户评价第 {index} 款新品拿铁口味很好喝。[S{index}]"
        for index in range(1, 9)
    )
    for paragraph in agent.state.paragraphs:
        paragraph.research.latest_summary = summary
        paragraph.research.summary_status = "grounded"

    report = agent._generate_final_report()

    assert len(agent.state.evidence_catalog.entries) == 8
    assert report.count("## 原始证据索引") == 1
    for index in range(1, 9):
        assert report.count(f"- [S{index}]") == 1
    assert "[S9]" not in report
    assert "[S24]" not in report


def test_global_formatting_runtime_error_cannot_bypass_catalog_validation():
    agent = make_agent()
    formatter = RuntimeFailingFormatter()
    agent.report_formatting_node = formatter
    paragraph_index = agent.state.add_paragraph("新品反馈", "新品和反馈")
    agent._register_evidence_results(
        paragraph_index,
        "星巴克八月新品反馈",
        [evidence(1)],
    )
    research = agent.state.paragraphs[paragraph_index].research
    research.latest_summary = "用户评价第 1 款新品拿铁口味很好喝。[S1]"
    research.summary_status = "grounded"

    with pytest.raises(CatalogIntegrityError):
        agent._generate_final_report()

    assert formatter.fallback_called is False
    assert agent.state.final_report == ""


def test_admission_rejects_brand_only_record_before_catalog_or_history():
    agent = make_agent()
    paragraph_index = agent.state.add_paragraph("新品反馈", "新品和反馈")
    unrelated = {
        "title": "星巴克BGM音乐收藏",
        "content": "适合睡眠和学习的爵士背景音乐。",
        "url": "https://example.test/bgm",
        "platform": "bili",
        "source_table": "bilibili_video",
        "content_type": "video",
        "source_keyword": "星巴克八月 新品",
    }

    accepted = agent._register_evidence_results(
        paragraph_index, "星巴克八月 新品", [unrelated]
    )

    assert accepted == []
    assert agent.state.evidence_catalog.entries == ()
    assert agent.state.paragraphs[paragraph_index].research.search_history == []
    assert agent.state.paragraphs[paragraph_index].research.evidence_refs == []


def test_legacy_mode_preserves_old_append_behavior():
    agent = make_agent()
    agent.config.INSIGHT_EVIDENCE_CATALOG_MODE = "legacy"
    agent.state = State(
        query=agent.query_contract.original_query,
        evidence_schema_version=1,
        evidence_catalog_mode="legacy",
    )
    paragraph_index = agent.state.add_paragraph("旧段落", "旧逻辑")
    rows = [evidence(1)]

    agent._register_evidence_results(paragraph_index, "query-1", rows)
    agent._register_evidence_results(paragraph_index, "query-2", rows)

    assert len(agent.state.paragraphs[paragraph_index].research.search_history) == 2
    assert agent.state.paragraphs[paragraph_index].research.evidence_refs == []


def test_admission_logs_counts_without_source_bodies(monkeypatch):
    agent = make_agent()
    paragraph_index = agent.state.add_paragraph("新品反馈", "新品和反馈")
    messages = []

    def capture(message, *args):
        rendered = str(message)
        for value in args:
            rendered = rendered.replace("{}", str(value), 1)
        messages.append(rendered)

    monkeypatch.setattr("InsightEngine.agent.logger.info", capture)
    accepted = agent._register_evidence_results(
        paragraph_index,
        "星巴克八月新品反馈",
        [
            evidence(1),
            {
                **evidence(2),
                "title": "爵士乐收藏",
                "content": "适合学习的背景音乐",
                "source_keyword": "星巴克八月新品反馈",
            },
            {
                **evidence(3),
                "title": "星巴克门店日常",
                "content": "员工排班记录",
            },
        ],
    )

    joined = "\n".join(messages)
    assert len(accepted) == 1
    assert "admission_rejected_subject=1" in joined
    assert "admission_rejected_facet=2" in joined
    assert "accepted_search_history=1" in joined
    assert "适合学习的背景音乐" not in joined
    assert "员工排班记录" not in joined


def test_verified_parent_comment_enters_search_history_with_binding():
    agent = make_agent()
    agent.query_contract = QueryContract.from_components(
        original_query="分析iPhone17的大众反馈情况",
        topic="iPhone17",
        topic_aliases=("iPhone 17", "iPhone-17", "苹果iPhone17"),
        facets=("反馈",),
    )
    agent.state = State(query=agent.query_contract.original_query)
    paragraph_index = agent.state.add_paragraph("用户反馈", "反馈事实")
    comment = QueryResult(
        platform="weibo",
        content_type="comment",
        title_or_content="信号差",
        content="信号差",
        url="https://weibo.test/post-1",
        source_keyword="iPhone17",
        source_table="weibo_note_comment",
        source_id="comment-1",
        parent_source_id="post-1",
        parent_source_table="weibo_note",
        parent_subject_verified=True,
    )
    raw = DeepSearchAgent._search_result_to_evidence(comment, "iPhone17 反馈")

    accepted = agent._register_evidence_results(
        paragraph_index, "iPhone17 反馈", [raw]
    )

    assert len(accepted) == 1
    history = agent.state.paragraphs[paragraph_index].research.search_history
    assert len(history) == 1
    assert history[0].content == "信号差"
    assert history[0].parent_source_id == "post-1"
    assert history[0].parent_subject_verified is True
