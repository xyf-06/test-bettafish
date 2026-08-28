import json

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.nodes.report_structure_node import ReportStructureNode
from InsightEngine.section_plan import build_candidate_sections, select_sections
from InsightEngine.state import DEGRADED_SUMMARY, EvidenceCatalog, Paragraph, State
from InsightEngine.utils.evidence_admission import EvidenceAdmissionPolicy
from InsightEngine.utils.evidence_completeness import evaluate_evidence_completeness
from InsightEngine.utils.evidence_readiness import evaluate_evidence_readiness
from InsightEngine.utils.query_contract import QueryContract
from InsightEngine.utils.research_errors import AllParagraphsInsufficientError


def contract(query="星巴克最近新品内容和大众反馈", facets=("新品", "反馈")):
    return QueryContract.from_components(
        original_query=query,
        topic="星巴克",
        facets=facets,
    )


class FakeLLM:
    def __init__(self, response):
        self.response = response

    def stream_invoke_to_string(self, *_args, **_kwargs):
        return self.response


def feedback_comment(content="太甜了"):
    return {
        "platform": "dy",
        "source_table": "douyin_aweme_comment",
        "content_type": "comment",
        "source_id": "comment-1",
        "parent_source_id": "aweme-1",
        "parent_source_table": "douyin_aweme",
        "parent_subject_verified": True,
        "title": "",
        "content": content,
        "url": "https://example.test/aweme-1",
        "published_date": "2026-08-27",
        "engagement": {"likes": 3},
    }


def test_feedback_outline_is_dynamic_and_excludes_official_product_sections():
    sections = build_candidate_sections(contract())

    assert [item.section_kind for item in sections] == [
        "public_feedback",
        "qualitative_sentiment",
    ]
    assert len(sections) != 5
    assert all(not item.section_kind.startswith("official_") for item in sections)


def test_malformed_llm_outline_uses_capability_fallback_and_state_round_trip():
    value = contract()
    node = ReportStructureNode(
        FakeLLM('[{"section_id":"insight_public_feedback","title":"截断'),
        value.original_query,
        query_contract=value,
        max_paragraphs=3,
    )

    state = node.mutate_state(state=State())
    restored = State.from_dict(state.to_dict())

    assert [item.section_kind for item in restored.paragraphs] == [
        "public_feedback",
        "qualitative_sentiment",
    ]
    assert all(item.section_id and item.research_questions for item in restored.paragraphs)
    assert all(item.title not in {"研究概述", "深度分析"} for item in restored.paragraphs)


def test_llm_cannot_add_an_unauthorized_official_product_section():
    value = contract()
    response = json.dumps(
        [
            {
                "section_id": "official_product",
                "title": "官方产品全景",
                "research_questions": ["官方价格和发布日期是什么？"],
            },
            {
                "section_id": "insight_public_feedback",
                "title": "星巴克新品真实反馈",
                "research_questions": ["用户明确提到了哪些体验？"],
            },
        ],
        ensure_ascii=False,
    )
    state = ReportStructureNode(
        FakeLLM(response),
        value.original_query,
        query_contract=value,
        max_paragraphs=3,
    ).mutate_state(state=State())

    assert [item.section_id for item in state.paragraphs] == [
        "insight_public_feedback",
        "insight_qualitative_sentiment",
    ]
    assert state.paragraphs[0].title == "星巴克新品真实反馈"
    assert all(item.title != "官方产品全景" for item in state.paragraphs)


@pytest.mark.parametrize(
    "decoration",
    [
        {
            "section_id": "insight_public_feedback",
            "title": "官方价格与发布日期",
            "research_questions": ["官方价格和发布日期是什么？"],
        },
        {
            "section_id": "insight_public_feedback",
            "title": 2026,
            "research_questions": ["用户明确提到了哪些体验？"],
        },
        {
            "section_id": "insight_public_feedback",
            "title": "用户官方售价与首发时间",
            "research_questions": ["用户想了解哪些产品参数？"],
        },
        {
            "section_id": "insight_public_feedback",
            "title": "用户关心的开卖日",
            "research_questions": ["用户想知道多少钱？"],
        },
        {
            "section_id": "insight_public_feedback",
            "title": "用户关注新品推出信息",
            "research_questions": ["用户想知道何时发布？"],
        },
    ],
)
def test_authorized_id_with_prohibited_or_non_string_decoration_falls_back(decoration):
    value = contract()
    state = ReportStructureNode(
        FakeLLM(json.dumps([decoration], ensure_ascii=False)),
        value.original_query,
        query_contract=value,
        max_paragraphs=3,
    ).mutate_state(state=State())

    assert state.paragraphs[0].title == "可验证的公众反馈"
    assert state.paragraphs[0].research_questions[0].startswith("用户对实际体验")


def test_official_only_query_has_no_insight_candidate_sections():
    value = contract("核验星巴克官方发布日期和价格", facets=("发布日期", "价格"))

    assert build_candidate_sections(value) == ()
    with pytest.raises(ValueError, match="section plan"):
        ReportStructureNode(
            FakeLLM("[]"),
            value.original_query,
            query_contract=value,
            max_paragraphs=3,
        ).run()


def test_verified_parent_comment_covers_feedback_without_literal_feedback_word():
    value = contract()
    row = feedback_comment()
    decision = EvidenceAdmissionPolicy(value).evaluate(row)
    row["matched_facets"] = list(decision.matched_facets)

    completeness = evaluate_evidence_completeness(
        [row],
        contract=value,
        section_kind="public_feedback",
        required_dimensions=("public_feedback",),
        optional_dimensions=("positive_feedback", "negative_feedback"),
    )
    readiness = evaluate_evidence_readiness(
        [row],
        section_kind="public_feedback",
        required_dimensions=("public_feedback",),
        evidence_completeness=completeness.as_prompt_payload(),
    )

    assert decision.accepted is True
    assert "public_feedback" in decision.matched_facets
    assert completeness.missing_mandatory_dimensions == ()
    assert readiness.readiness_level != "insufficient"
    assert "NO_VERIFIABLE_DENOMINATOR" not in readiness.reason_codes


def test_qualitative_sentiment_keeps_content_and_limits_only_percentage():
    value = contract()
    row = feedback_comment()
    decision = EvidenceAdmissionPolicy(value).evaluate(row)
    row["matched_facets"] = list(decision.matched_facets)

    result = evaluate_evidence_completeness(
        [row],
        contract=value,
        section_kind="qualitative_sentiment",
        required_dimensions=("qualitative_sentiment",),
        optional_dimensions=("quantitative_sentiment",),
    )

    assert result.missing_mandatory_dimensions == ()
    assert result.status_for("qualitative_sentiment") == "covered"
    assert result.status_for("quantitative_sentiment") == "not_covered"
    assert result.scope_limitations == (
        "缺少可验证分母、分类方法或时间范围，未生成情感比例结论。",
    )


def test_negative_phrases_do_not_also_match_positive_substrings():
    value = contract()
    decision = EvidenceAdmissionPolicy(value).evaluate(
        feedback_comment("不喜欢，而且不会回购")
    )

    assert "negative_feedback" in decision.matched_facets
    assert "positive_feedback" not in decision.matched_facets


def test_official_product_record_is_not_reclassified_as_public_feedback():
    value = contract()
    decision = EvidenceAdmissionPolicy(value).evaluate(
        {
            **feedback_comment("星巴克新品公布口味与价格。"),
            "platform": "official",
            "source_table": "official_product",
            "content_type": "official_product",
            "parent_source_id": "",
            "parent_source_table": "",
            "parent_subject_verified": False,
        }
    )

    assert "新品" in decision.matched_facets
    assert "public_feedback" not in decision.matched_facets


def test_promotional_post_with_price_is_not_public_feedback():
    value = contract()
    decision = EvidenceAdmissionPolicy(value).evaluate(
        {
            **feedback_comment("星巴克新品价格29元，8月27日上市。"),
            "content_type": "post",
            "parent_source_id": "",
            "parent_source_table": "",
            "parent_subject_verified": False,
        }
    )

    assert "public_feedback" not in decision.matched_facets


@pytest.mark.parametrize(
    ("content_type", "content"),
    [
        ("review", "包装变了"),
        ("answer", "包装变了"),
        ("post", "我觉得包装普通"),
    ],
)
def test_direct_or_explicit_opinion_feedback_bypasses_old_literal_gate(
    content_type, content
):
    value = contract()
    decision = EvidenceAdmissionPolicy(value).evaluate(
        {
            **feedback_comment(content),
            "title": "星巴克新品体验",
            "content_type": content_type,
            "parent_source_id": "" if content_type != "comment" else "aweme-1",
            "parent_source_table": "" if content_type != "comment" else "douyin_aweme",
            "parent_subject_verified": False,
        }
    )

    assert decision.accepted is True
    assert "public_feedback" in decision.matched_facets


def test_positive_user_post_can_coexist_with_promotional_context():
    value = contract()
    decision = EvidenceAdmissionPolicy(value).evaluate(
        {
            **feedback_comment("新品上市了，真的好喝，推荐"),
            "title": "星巴克新品体验",
            "content_type": "post",
            "parent_source_id": "",
            "parent_source_table": "",
            "parent_subject_verified": False,
        }
    )

    assert decision.accepted is True
    assert "positive_feedback" in decision.matched_facets


def test_unclassified_feedback_does_not_claim_neutral_sentiment():
    value = contract()
    row = feedback_comment("包装变了")
    decision = EvidenceAdmissionPolicy(value).evaluate(row)
    row["matched_facets"] = list(decision.matched_facets)

    result = evaluate_evidence_completeness(
        [row],
        contract=value,
        section_kind="qualitative_sentiment",
        required_dimensions=("qualitative_sentiment",),
    )

    assert "public_feedback" in decision.matched_facets
    assert "neutral_feedback" not in decision.matched_facets
    assert "qualitative_sentiment" in result.missing_mandatory_dimensions


def test_neutral_feedback_covers_qualitative_sentiment():
    value = contract()
    row = feedback_comment("包装变了，味道一般")
    decision = EvidenceAdmissionPolicy(value).evaluate(row)
    row["matched_facets"] = list(decision.matched_facets)

    result = evaluate_evidence_completeness(
        [row],
        contract=value,
        section_kind="qualitative_sentiment",
        required_dimensions=("qualitative_sentiment",),
    )

    assert "neutral_feedback" in decision.matched_facets
    assert result.missing_mandatory_dimensions == ()


def test_one_mixed_comment_cannot_prove_two_sided_controversy():
    value = contract("星巴克新品争议", facets=("争议", "反馈"))
    row = feedback_comment("有点喜欢，但太甜而且不会回购")
    decision = EvidenceAdmissionPolicy(value).evaluate(row)
    row["matched_facets"] = list(decision.matched_facets)

    result = evaluate_evidence_completeness(
        [row],
        contract=value,
        section_kind="controversy",
        required_dimensions=("controversy",),
    )

    assert "controversy" in result.missing_mandatory_dimensions


def test_max_paragraphs_uses_priority_not_input_prefix():
    value = contract(
        "星巴克反馈、情感、热度、平台差异和争议",
        ("反馈", "情感", "热度", "平台差异", "争议"),
    )
    candidates = tuple(reversed(build_candidate_sections(value)))

    selected = select_sections(value, 3, candidates=candidates)

    assert [item.section_kind for item in selected] == [
        "public_feedback",
        "qualitative_sentiment",
        "heat_trend",
    ]


def test_formatter_still_fails_closed_when_every_section_has_no_evidence():
    paragraphs = [
        {
            "title": "公众反馈",
            "paragraph_latest_state": "证据不足，未生成结论。",
            "summary_status": "evidence_insufficient",
            "evidence_refs": [],
            "failure_code": "EVIDENCE_INSUFFICIENT",
        }
    ]

    with pytest.raises(AllParagraphsInsufficientError):
        ReportFormattingNode(FakeLLM("unused")).run(
            paragraphs,
            evidence_catalog=EvidenceCatalog(),
            evidence_catalog_mode="global",
        )


def test_agent_registration_persists_admission_labels_in_catalog_and_history():
    value = contract()
    agent = object.__new__(DeepSearchAgent)
    agent.query_contract = value
    agent.state = State(query=value.original_query)
    index = agent.state.add_paragraph(
        "真实反馈",
        "用户反馈",
        section_id="insight_public_feedback",
        section_kind="public_feedback",
        priority=100,
        required_dimensions=("public_feedback",),
        optional_dimensions=("positive_feedback", "negative_feedback"),
        research_questions=("用户提到了哪些体验？",),
    )

    accepted = agent._register_evidence_results(index, "星巴克反馈", [feedback_comment()])

    assert len(accepted) == 1
    assert "public_feedback" in agent.state.evidence_catalog.entries[0].matched_facets
    assert "negative_feedback" in agent.state.evidence_catalog.entries[0].matched_facets
    history = agent.state.paragraphs[index].research.search_history
    assert history[0].matched_facets == [
        "反馈",
        "public_feedback",
        "negative_feedback",
    ]


def test_grounded_section_keeps_content_and_appends_fixed_optional_limitation():
    value = contract()
    row = feedback_comment()
    decision = EvidenceAdmissionPolicy(value).evaluate(row)
    row["matched_facets"] = list(decision.matched_facets)
    catalog = EvidenceCatalog()
    registration = catalog.register(row)
    completeness = evaluate_evidence_completeness(
        [row],
        contract=value,
        section_kind="public_feedback",
        required_dimensions=("public_feedback",),
        optional_dimensions=("positive_feedback", "negative_feedback"),
    )

    report = ReportFormattingNode(FakeLLM("unused")).run(
        [
            {
                "title": "真实反馈",
                "paragraph_latest_state": "太甜了。[S1]",
                "summary_status": "grounded",
                "evidence_refs": [registration.evidence_key],
                "failure_code": "",
                "evidence_completeness": completeness.as_prompt_payload(),
            }
        ],
        evidence_catalog=catalog,
        evidence_catalog_mode="global",
    )

    assert "太甜了。[S1]" in report
    assert "正面反馈证据不足，未生成结论。" in report
    section = report.split("## 真实反馈", 1)[1].split("## 原始证据索引", 1)[0]
    assert DEGRADED_SUMMARY not in [line.strip() for line in section.splitlines()]


def test_v2_catalog_state_is_upgraded_when_loaded():
    payload = State().to_dict()
    payload["evidence_schema_version"] = 2
    payload["evidence_catalog"]["schema_version"] = 2

    restored = State.from_dict(payload)

    assert restored.evidence_schema_version == 3
    assert restored.evidence_catalog.schema_version == 3
