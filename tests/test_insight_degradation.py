import pytest

from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.nodes.summary_node import FirstSummaryNode
from InsightEngine.state.state import Paragraph, Research, State
from InsightEngine.utils.evidence_guard import EvidenceGuardError
from InsightEngine.utils.research_errors import (
    AllParagraphsInsufficientError,
    CatalogIntegrityError,
    ModelOutputUngroundedError,
)
from InsightEngine.agent import DeepSearchAgent


class ExplodingLLM:
    def __init__(self, response=None):
        self.calls = 0
        self.response = response

    def stream_invoke_to_string(self, *args, **kwargs):
        self.calls += 1
        if isinstance(self.response, Exception):
            raise self.response
        return self.response or '{"paragraph_latest_state":""}'


def _input(content="用户表示新品口味偏甜。"):
    return {
        "title": "新品反馈",
        "content": "分析新品反馈",
        "search_query": "新品 反馈",
        "search_results": [],
        "evidence_sources": [{"title": "新品反馈", "content": content}],
    }


def test_research_state_round_trips_explicit_degradation_metadata():
    research = Research(
        latest_summary="证据不足，未生成结论。",
        summary_status="evidence_insufficient",
        evidence_refs=[],
        failure_code="EVIDENCE_INSUFFICIENT",
        failure_stage="evidence_readiness",
        task_action="degrade_paragraph",
        attempts_used=0,
        reason_codes=["CORE_FACET_UNCOVERED"],
    )

    restored = Research.from_dict(research.to_dict())

    assert restored.summary_status == "evidence_insufficient"
    assert restored.evidence_refs == []
    assert restored.failure_code == "EVIDENCE_INSUFFICIENT"
    assert restored.failure_stage == "evidence_readiness"
    assert restored.task_action == "degrade_paragraph"
    assert restored.attempts_used == 0
    assert restored.reason_codes == ["CORE_FACET_UNCOVERED"]
    assert restored.is_completed is False


def test_nonempty_candidate_does_not_implicitly_become_grounded():
    research = Research(latest_summary="尚未校验的候选摘要。[S1]")

    assert research.summary_status == "pending"


def test_guard_failure_is_model_output_ungrounded_and_catalog_failure_is_fatal():
    with pytest.raises(ModelOutputUngroundedError) as output_error:
        from InsightEngine.utils.evidence_guard import build_evidence_pack, enforce_grounded_text

        pack = build_evidence_pack([{"title": "证据", "content": "用户关注新品。"}])
        enforce_grounded_text("大众一致好评。[S1]", pack)

    assert output_error.value.error_code == "MODEL_OUTPUT_UNGROUNDED"
    with pytest.raises(CatalogIntegrityError) as catalog_error:
        from InsightEngine.utils.evidence_guard import validate_evidence_pack, EvidencePack, EvidenceSource

        validate_evidence_pack(
            EvidencePack((EvidenceSource("S1", "标题", "正文"), EvidenceSource("S1", "重复", "正文")))
        )

    assert catalog_error.value.paragraph_degradable is False


def test_first_summary_mutate_state_degrades_after_model_retries_without_saving_candidate():
    llm = ExplodingLLM('{"paragraph_latest_state":"大众一致好评。[S1]"}')
    node = FirstSummaryNode(llm)
    state = State(
        query="新品",
        paragraphs=[Paragraph(title="新品反馈", content="反馈")],
    )

    updated = node.mutate_state(_input(), state, 0)

    research = updated.paragraphs[0].research
    assert research.summary_status == "evidence_insufficient"
    assert research.latest_summary == "证据不足，未生成结论。"
    assert research.failure_code == "MODEL_OUTPUT_UNGROUNDED"
    assert research.failure_stage == "summary_generation"
    assert research.task_action == "degrade_paragraph"
    assert research.attempts_used == 2
    assert research.is_completed is True
    assert llm.calls == 2


def test_first_summary_readiness_failure_degrades_without_calling_llm():
    llm = ExplodingLLM()
    node = FirstSummaryNode(llm)
    state = State(paragraphs=[Paragraph(title="反馈")])

    updated = node.mutate_state(
        {
            "title": "反馈",
            "content": "分析用户反馈",
            "search_query": "新品 反馈",
            "search_results": [],
            "evidence_sources": [
                {"title": "只有标题", "source_keyword": "新品 反馈"}
            ],
            "facets": ["反馈"],
        },
        state,
        0,
    )

    research = updated.paragraphs[0].research
    assert llm.calls == 0
    assert research.failure_code == "EVIDENCE_INSUFFICIENT"
    assert research.failure_stage == "evidence_readiness"
    assert research.attempts_used == 0
    assert research.reason_codes == ["NO_SUBSTANTIVE_CONTENT"]


def test_grounded_numeric_citation_is_normalized_in_state_refs():
    llm = ExplodingLLM(
        '{"paragraph_latest_state":"用户表示新品口味偏甜。[1]"}'
    )
    state = State(paragraphs=[Paragraph(title="反馈")])

    FirstSummaryNode(llm).mutate_state(_input(), state, 0)

    assert state.paragraphs[0].research.summary_status == "grounded"
    assert state.paragraphs[0].research.evidence_refs == ["S1"]


def test_final_formatter_accepts_mixed_grounded_and_degraded_paragraphs():
    formatter = ReportFormattingNode(ExplodingLLM())

    report = formatter.run([
        {
            "title": "已验证",
            "paragraph_latest_state": "用户关注新品口味。[S1]",
            "summary_status": "grounded",
            "evidence_sources": [{"title": "反馈", "content": "用户关注新品口味。"}],
        },
        {
            "title": "证据不足",
            "paragraph_latest_state": "证据不足，未生成结论。",
            "summary_status": "evidence_insufficient",
            "failure_code": "EVIDENCE_INSUFFICIENT",
            "evidence_sources": [],
        },
    ])

    assert "用户关注新品口味。[S1]" in report
    assert "证据不足，未生成结论。" in report


def test_final_formatter_rejects_all_degraded_report():
    formatter = ReportFormattingNode(ExplodingLLM())

    with pytest.raises(AllParagraphsInsufficientError):
        formatter.run([
            {
                "title": "证据不足",
                "paragraph_latest_state": "证据不足，未生成结论。",
                "summary_status": "evidence_insufficient",
                "failure_code": "EVIDENCE_INSUFFICIENT",
                "evidence_sources": [],
            }
        ])


def test_final_formatter_rejects_inconsistent_declared_evidence_refs():
    formatter = ReportFormattingNode(ExplodingLLM())

    with pytest.raises(CatalogIntegrityError, match="evidence_refs"):
        formatter.run([
            {
                "title": "引用不一致",
                "paragraph_latest_state": "用户关注新品口味。[S1]",
                "summary_status": "grounded",
                "evidence_refs": ["S2"],
                "evidence_sources": [
                    {"title": "反馈", "content": "用户关注新品口味。"}
                ],
            }
        ])


def test_final_formatter_rejects_degraded_state_without_allowed_failure_code():
    formatter = ReportFormattingNode(ExplodingLLM())

    with pytest.raises(CatalogIntegrityError, match="failure_code"):
        formatter.run([
            {
                "title": "伪造降级",
                "paragraph_latest_state": "证据不足，未生成结论。",
                "summary_status": "evidence_insufficient",
                "failure_code": "RUNTIME_FAILURE",
                "evidence_sources": [],
            }
        ])


def test_agent_continues_with_later_paragraph_after_degradable_failure():
    agent = object.__new__(DeepSearchAgent)
    agent.state = State(
        paragraphs=[
            Paragraph(title="不足段落"),
            Paragraph(title="后续段落"),
        ]
    )
    calls = []

    def initial(index):
        calls.append(index)
        if index == 0:
            raise ModelOutputUngroundedError("candidate rejected")
        research = agent.state.paragraphs[index].research
        research.latest_summary = "后续证据已通过。[S1]"
        research.summary_status = "grounded"

    agent._initial_search_and_summary = initial
    agent._reflection_loop = lambda index: None

    agent._process_paragraphs()

    assert calls == [0, 1]
    assert agent.state.paragraphs[0].research.summary_status == "evidence_insufficient"
    assert agent.state.paragraphs[1].research.summary_status == "grounded"


def test_agent_degrades_previous_grounded_summary_after_reflection_validation_failure():
    agent = object.__new__(DeepSearchAgent)
    agent.state = State(
        paragraphs=[
            Paragraph(
                title="反思失败",
                research=Research(
                    latest_summary="已被证明无法通过当前证据复验。[S1]",
                    summary_status="grounded",
                    evidence_refs=["S1"],
                ),
            )
        ]
    )

    agent._degrade_paragraph(
        0,
        ModelOutputUngroundedError("反思候选与上一版摘要均未通过证据校验"),
    )

    research = agent.state.paragraphs[0].research
    assert research.summary_status == "evidence_insufficient"
    assert research.latest_summary == "证据不足，未生成结论。"
    assert research.evidence_refs == []
    assert research.failure_code == "MODEL_OUTPUT_UNGROUNDED"


def test_agent_does_not_degrade_catalog_integrity_failure():
    agent = object.__new__(DeepSearchAgent)
    agent.state = State(paragraphs=[Paragraph(title="目录异常")])
    agent._initial_search_and_summary = lambda index: (_ for _ in ()).throw(
        CatalogIntegrityError("duplicate citation")
    )
    agent._reflection_loop = lambda index: None

    with pytest.raises(CatalogIntegrityError):
        agent._process_paragraphs()


def test_agent_does_not_degrade_runtime_failure():
    agent = object.__new__(DeepSearchAgent)
    agent.state = State(paragraphs=[Paragraph(title="数据库异常")])
    agent._initial_search_and_summary = lambda index: (_ for _ in ()).throw(
        RuntimeError("database disconnected")
    )
    agent._reflection_loop = lambda index: None

    with pytest.raises(RuntimeError, match="database disconnected"):
        agent._process_paragraphs()
