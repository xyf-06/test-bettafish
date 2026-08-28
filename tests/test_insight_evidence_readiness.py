import pytest

from InsightEngine.utils.evidence_readiness import (
    evaluate_evidence_readiness,
)
from InsightEngine.utils.research_errors import (
    EvidenceInsufficientError,
    ModelOutputUngroundedError,
    RuntimeResearchError,
)


def _source(content, *, author="", platform="", source_id=""):
    return {
        "title": "新品反馈",
        "content": content,
        "author": author,
        "platform": platform,
        "platform_source_id": source_id,
    }


def test_empty_or_bodyless_sources_are_insufficient_for_feedback():
    result = evaluate_evidence_readiness(
        [{"title": "新品反馈", "source_keyword": "新品反馈"}],
        requested_facets=("口味", "反馈"),
    )

    assert result.readiness_level == "insufficient"
    assert "NO_SUBSTANTIVE_CONTENT" in result.reason_codes
    assert "source_keyword" not in result.allowed_claim_types


def test_one_independent_source_only_allows_direct_claims():
    result = evaluate_evidence_readiness(
        [_source("用户表示新品口味偏甜。", author="a", platform="xhs", source_id="1")],
        requested_facets=("口味",),
    )

    assert result.readiness_level == "direct_only"
    assert result.independent_source_count == 1
    assert "direct_fact" in result.allowed_claim_types
    assert "sample_theme" not in result.allowed_claim_types


def test_three_independent_sources_allow_qualitative_sample_only():
    result = evaluate_evidence_readiness(
        [
            _source("用户表示新品口味偏甜。", author="a", platform="xhs", source_id="1"),
            _source("消费者提到新品口味偏甜。", author="b", platform="dy", source_id="2"),
            _source("评论认为新品口味偏甜。", author="c", platform="wb", source_id="3"),
        ],
        requested_facets=("口味",),
    )

    assert result.readiness_level == "qualitative_sample"
    assert result.independent_source_count == 3
    assert "sample_theme" in result.allowed_claim_types
    assert "aggregate" not in result.allowed_claim_types


def test_duplicate_author_and_duplicate_body_do_not_meet_sample_threshold():
    result = evaluate_evidence_readiness(
        [
            _source("用户表示新品口味偏甜。", author="a", platform="xhs", source_id="1"),
            _source("用户表示新品口味偏甜。", author="a", platform="dy", source_id="2"),
            _source("用户表示新品口味偏甜。", author="b", platform="wb", source_id="3"),
        ],
        requested_facets=("口味",),
    )

    assert result.independent_source_count == 1
    assert result.readiness_level == "direct_only"


def test_same_body_from_different_authors_is_one_independent_sample():
    result = evaluate_evidence_readiness(
        [
            _source("用户表示新品口味偏甜。", author="a", source_id="1"),
            _source("用户表示新品口味偏甜。", author="b", source_id="2"),
            _source("用户表示新品口味偏甜。", author="c", source_id="3"),
        ],
        requested_facets=("口味",),
    )

    assert result.independent_source_count == 1
    assert result.readiness_level == "direct_only"


def test_records_without_denominator_cannot_support_aggregate_claims():
    result = evaluate_evidence_readiness(
        [
            _source("用户表示新品口味偏甜。", author="a", source_id="1"),
            _source("消费者提到新品口味偏甜。", author="b", source_id="2"),
            _source("评论认为新品口味偏甜。", author="c", source_id="3"),
        ],
        requested_facets=("口味",),
    )

    assert "aggregate" not in result.allowed_claim_types
    assert "NO_VERIFIABLE_DENOMINATOR" in result.reason_codes


def test_aggregate_requires_denominator_method_and_time_scope():
    incomplete = evaluate_evidence_readiness(
        [_source("共统计100条反馈，其中60条正面。", author="a")],
        requested_facets=("反馈",),
    )
    complete = evaluate_evidence_readiness(
        [_source("2026年8月1日至8月7日，对100条反馈按正负面分类统计，其中60条正面。", author="a")],
        requested_facets=("反馈",),
    )

    assert incomplete.readiness_level == "direct_only"
    assert "NO_TIME_SCOPE" in incomplete.reason_codes
    assert complete.readiness_level == "aggregate_supported"


def test_words_containing_zhi_or_dao_do_not_count_as_time_scope():
    result = evaluate_evidence_readiness(
        [
            _source(
                "共统计100条反馈并按正负面分类，消费者甚至提到新品口味偏甜。",
                author="a",
            )
        ],
        requested_facets=("反馈",),
    )

    assert result.readiness_level == "direct_only"
    assert "NO_TIME_SCOPE" in result.reason_codes


def test_typed_errors_expose_stable_action_metadata():
    insufficient = EvidenceInsufficientError("no evidence")
    ungrounded = ModelOutputUngroundedError("bad candidate")
    runtime = RuntimeResearchError("database down")

    assert insufficient.error_code == "EVIDENCE_INSUFFICIENT"
    assert insufficient.paragraph_degradable is True
    assert ungrounded.error_code == "MODEL_OUTPUT_UNGROUNDED"
    assert ungrounded.paragraph_degradable is True
    assert runtime.error_code == "RUNTIME_FAILURE"
    assert runtime.paragraph_degradable is False
