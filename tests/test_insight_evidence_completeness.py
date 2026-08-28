import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.state import EvidenceCatalog, Paragraph, Research, State
from InsightEngine.utils.evidence_completeness import (
    evaluate_evidence_completeness,
)
from InsightEngine.utils.query_contract import QueryContract
from InsightEngine.utils.evidence_readiness import evaluate_evidence_readiness
from InsightEngine.utils.research_errors import EvidenceInsufficientError


def _contract(*, market=True):
    market_text = "中国大陆" if market else ""
    return QueryContract.from_components(
        original_query=f"分析星巴克{market_text}2026年8月新品内容以及大众反馈",
        topic="星巴克",
        facets=("新品", "口味", "反馈"),
        date_range={"start_date": "2026-08-01", "end_date": "2026-08-31"},
    )


def _source(
    source_id,
    content,
    *,
    content_type="post",
    published_date="2026-08-08",
    platform="xhs",
    source_table="xhs_note",
):
    return {
        "source_id": source_id,
        "title": "星巴克新品",
        "content": content,
        "content_type": content_type,
        "published_date": published_date,
        "platform": platform,
        "source_table": source_table,
        "url": f"https://example.test/{source_id}",
    }


def _complete_sources():
    return [
        _source(
            "official-ube",
            "星巴克中国于2026年8月5日在中国大陆上新UBE风味抹茶拿铁，"
            "产品采用芋香风味并公布了售价。",
            content_type="official_announcement",
            published_date="2026-08-05",
            platform="official",
            source_table="official_product",
        ),
        _source("positive-1", "用户试喝星巴克UBE新品后评价芋香浓郁、很好喝，愿意推荐。"),
        _source("negative-1", "用户试喝星巴克UBE新品后反馈口味偏甜、价格偏高，不会回购。"),
    ]


def test_complete_product_feedback_matrix_is_covered():
    result = evaluate_evidence_completeness(
        _complete_sources(),
        contract=_contract(),
        section_title="新品内容与大众反馈",
    )

    for dimension in (
        "product_identity",
        "authoritative_launch_fact",
        "date",
        "market",
        "attributes",
        "positive_feedback",
        "negative_feedback",
    ):
        assert result.status_for(dimension) == "covered"
    assert result.missing_mandatory_dimensions == ()
    assert result.targeted_query_facets == ()


def test_unofficial_launch_is_partial_and_never_proves_authoritative_fact():
    result = evaluate_evidence_completeness(
        [
            _source(
                "rumor-1",
                "网友说星巴克2026年8月可能上新UBE风味抹茶拿铁，芋香明显。",
            ),
            _source("positive-1", "用户评价星巴克UBE新品很好喝。"),
        ],
        contract=_contract(),
        section_title="新品内容与大众反馈",
    )

    assert result.status_for("authoritative_launch_fact") == "partially_covered"
    assert "authoritative_launch_fact" in result.missing_mandatory_dimensions
    assert "官方上新信息" in result.targeted_query_facets
    assert all("不存在" not in text for text in result.scope_limitations)
    assert "权威上新事实证据不足，未生成结论。" in result.scope_limitations


def test_market_is_not_applicable_without_an_explicit_market_request():
    result = evaluate_evidence_completeness(
        _complete_sources(),
        contract=_contract(market=False),
        section_title="新品内容",
    )

    assert result.status_for("market") == "not_applicable"
    assert "market" not in result.missing_mandatory_dimensions


def test_feedback_section_requires_real_feedback_but_not_both_polarities_to_publish():
    result = evaluate_evidence_completeness(
        [_source("positive-1", "用户评价星巴克UBE新品很好喝，愿意推荐。")],
        contract=_contract(market=False),
        section_title="大众反馈",
    )

    assert result.status_for("positive_feedback") == "covered"
    assert result.status_for("negative_feedback") == "not_covered"
    assert "feedback" not in result.missing_mandatory_dimensions
    assert "负面反馈证据不足，未生成结论。" in result.scope_limitations


def test_unrelated_section_does_not_inherit_default_feedback_facets():
    contract = QueryContract.from_components(
        original_query="分析人工智能监管政策",
        topic="人工智能",
        facets=("趋势", "监管", "反馈"),
    )
    result = evaluate_evidence_completeness(
        [
            _source(
                "policy-1",
                "人工智能监管政策发布后明确了模型备案流程。",
                content_type="article",
            )
        ],
        contract=contract,
        section_title="监管政策进展",
    )

    assert result.missing_mandatory_dimensions == ()
    assert result.targeted_query_facets == ()
    assert result.status_for("positive_feedback") == "not_applicable"


def _agent_with_initial_feedback():
    contract = _contract()
    agent = object.__new__(DeepSearchAgent)
    agent.query_contract = contract
    agent.state = State(
        query=contract.original_query,
        paragraphs=[Paragraph(title="新品内容与大众反馈")],
    )
    agent._register_evidence_results(
        0,
        "星巴克 新品 反馈",
        [_source("positive-1", "用户评价星巴克UBE新品很好喝，愿意推荐。")],
        enforce_admission=False,
    )
    return agent


def test_agent_runs_one_targeted_retrieval_before_accepting_completeness():
    agent = _agent_with_initial_feedback()
    calls = []

    def retrieve(paragraph_index, completeness):
        calls.append((paragraph_index, completeness.targeted_query_facets))
        return [_complete_sources()[0]]

    agent._retrieve_completeness_evidence = retrieve

    result = agent._ensure_paragraph_evidence_completeness(0)

    assert len(calls) == 1
    assert result.missing_mandatory_dimensions == ()
    assert len(agent.state.evidence_catalog.entries) == 2
    assert (
        agent.state.paragraphs[0].research.evidence_completeness
        == result.as_prompt_payload()
    )


def test_agent_fails_closed_after_one_unsuccessful_targeted_retrieval():
    agent = _agent_with_initial_feedback()
    calls = []

    def retrieve(paragraph_index, completeness):
        calls.append((paragraph_index, completeness.targeted_query_facets))
        return []

    agent._retrieve_completeness_evidence = retrieve

    with pytest.raises(EvidenceInsufficientError) as captured:
        agent._ensure_paragraph_evidence_completeness(0)

    assert len(calls) == 1
    assert captured.value.attempts_used == 1
    assert "AUTHORITATIVE_LAUNCH_FACT_NOT_COVERED" in captured.value.reason_codes


def test_research_round_trip_preserves_completeness_payload():
    payload = evaluate_evidence_completeness(
        _complete_sources()[:2],
        contract=_contract(),
        section_title="新品内容与大众反馈",
    ).as_prompt_payload()

    restored = Research.from_dict(Research(evidence_completeness=payload).to_dict())

    assert restored.evidence_completeness == payload


def test_readiness_fails_closed_when_mandatory_completeness_is_missing():
    readiness = evaluate_evidence_readiness(
        [_source("positive-1", "用户评价星巴克UBE新品很好喝。")],
        requested_facets=("反馈",),
        evidence_completeness={
            "missing_mandatory_dimensions": ["authoritative_launch_fact"],
        },
    )

    assert readiness.readiness_level == "insufficient"
    assert "MANDATORY_EVIDENCE_INCOMPLETE" in readiness.reason_codes


class _ExplodingLLM:
    def stream_invoke_to_string(self, *args, **kwargs):
        raise AssertionError("deterministic formatting must not call LLM")


def test_formatter_appends_only_deterministic_scope_limitations():
    catalog = EvidenceCatalog()
    source = _source("positive-1", "用户评价星巴克UBE新品很好喝，愿意推荐。")
    registration = catalog.register(source)
    completeness = evaluate_evidence_completeness(
        [source],
        contract=_contract(market=False),
        section_title="大众反馈",
    )

    report = ReportFormattingNode(_ExplodingLLM()).run(
        [
            {
                "title": "大众反馈",
                "paragraph_latest_state": "用户评价星巴克UBE新品很好喝，愿意推荐。[S1]",
                "summary_status": "grounded",
                "evidence_refs": [registration.evidence_key],
                "evidence_completeness": completeness.as_prompt_payload(),
            }
        ],
        evidence_catalog=catalog,
        evidence_catalog_mode="global",
    )

    assert report.count("负面反馈证据不足，未生成结论。") == 1
    assert "不存在" not in report
