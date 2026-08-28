"""Deterministic pre-LLM assessment of what a source set can support."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .evidence_admission import feedback_semantic_labels


_DENOMINATOR_RE = re.compile(
    r"(?:共|总计|合计|样本|调查|比例|占比|百分比|人数|数量|数据|统计).{0,24}"
    r"(?:\d[\d,.]*\s*(?:%|％|人|家|条|份|个|例|项|次)?|多数|少数)",
    re.IGNORECASE,
)
_CLASSIFICATION_METHOD_RE = re.compile(
    r"(?:分类|编码|标注|口径|调查|问卷|抽样|统计|正负面|情感分析)",
    re.IGNORECASE,
)
_TIME_SCOPE_RE = re.compile(
    r"(?:\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|截至|期间|近\s*\d+\s*(?:天|周|月)|"
    r"(?:本|上|下)(?:周|月|季度|年度))",
    re.IGNORECASE,
)
@dataclass(frozen=True)
class ReadinessResult:
    readiness_level: str
    independent_source_count: int
    platform_count: int
    covered_facets: tuple[str, ...] = ()
    allowed_claim_types: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    policy_version: str = "strict-v1"
    has_verifiable_denominator: bool = False

    def as_prompt_payload(self) -> dict[str, Any]:
        return {
            "readiness_level": self.readiness_level,
            "independent_source_count": self.independent_source_count,
            "platform_count": self.platform_count,
            "covered_facets": list(self.covered_facets),
            "allowed_claim_types": list(self.allowed_claim_types),
            "reason_codes": list(self.reason_codes),
            "policy_version": self.policy_version,
        }


def _text(source: dict[str, Any]) -> str:
    return " ".join(
        str(source.get(field) or "").strip()
        for field in ("title", "content", "raw_content", "url")
    ).strip()


def _body(source: dict[str, Any]) -> str:
    return str(source.get("content") or source.get("raw_content") or "").strip()


def _normalized_body(source: dict[str, Any]) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", _body(source).casefold())


def _body_bigrams(body: str) -> set[str]:
    return {body[index:index + 2] for index in range(max(0, len(body) - 1))}


def _near_duplicate(left: str, right: str) -> bool:
    if left == right:
        return True
    if min(len(left), len(right)) < 12:
        return False
    left_parts = _body_bigrams(left)
    right_parts = _body_bigrams(right)
    union = left_parts | right_parts
    return bool(union) and len(left_parts & right_parts) / len(union) >= 0.9


def _independence_roots(sources: Sequence[dict[str, Any]]) -> list[int]:
    parents = list(range(len(sources)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parents[right_root] = left_root

    authors = [str(source.get("author") or source.get("user_id") or "").strip() for source in sources]
    bodies = [_normalized_body(source) for source in sources]
    for left in range(len(sources)):
        for right in range(left + 1, len(sources)):
            same_author = bool(authors[left]) and authors[left] == authors[right]
            if same_author or _near_duplicate(bodies[left], bodies[right]):
                union(left, right)
    return [find(index) for index in range(len(sources))]


def evaluate_evidence_readiness(
    sources: Iterable[dict[str, Any]] | None,
    *,
    requested_facets: Sequence[str] = (),
    policy_version: str = "strict-v1",
    evidence_completeness: Mapping[str, Any] | None = None,
    section_kind: str = "legacy",
    required_dimensions: Sequence[str] = (),
) -> ReadinessResult:
    """Assess source capability without calling an LLM.

    ``source_keyword`` is intentionally ignored. A title, URL, or query term
    without body text is not evidence for a user-feedback conclusion.
    """

    completeness_payload = evidence_completeness or {}
    if not isinstance(completeness_payload, Mapping):
        raise ValueError("evidence_completeness must be a mapping")
    missing_mandatory = completeness_payload.get("missing_mandatory_dimensions") or []
    if not isinstance(missing_mandatory, list) or not all(
        isinstance(item, str) and item for item in missing_mandatory
    ):
        raise ValueError("missing_mandatory_dimensions must be a string list")

    usable = [source for source in (sources or ()) if isinstance(source, dict) and _body(source)]
    reasons: list[str] = []
    if not usable:
        empty_reasons = ["NO_SUBSTANTIVE_CONTENT"]
        if missing_mandatory:
            empty_reasons.append("MANDATORY_EVIDENCE_INCOMPLETE")
        return ReadinessResult(
            readiness_level="insufficient",
            independent_source_count=0,
            platform_count=0,
            reason_codes=tuple(empty_reasons),
            policy_version=policy_version,
        )

    if section_kind != "legacy":
        return _evaluate_capability_readiness(
            usable,
            section_kind=section_kind,
            required_dimensions=required_dimensions,
            missing_mandatory=tuple(missing_mandatory),
            policy_version="insight-capability-v1",
        )

    covered = tuple(
        facet for facet in (str(value).strip() for value in requested_facets or ())
        if facet and any(facet.casefold() in _text(source).casefold() for source in usable)
    )
    if requested_facets and not covered:
        reasons.append("CORE_FACET_UNCOVERED")

    independence_roots = _independence_roots(usable)
    platforms = {
        str(source.get("platform") or source.get("source_table") or "").strip()
        for source in usable
    }
    platforms.discard("")
    denominator = any(bool(_DENOMINATOR_RE.search(_text(source))) for source in usable)
    classification_method = any(
        bool(_CLASSIFICATION_METHOD_RE.search(_text(source))) for source in usable
    )
    time_scope = any(bool(_TIME_SCOPE_RE.search(_text(source))) for source in usable)
    aggregate_supported = denominator and classification_method and time_scope
    independent_count = len(set(independence_roots))
    if not denominator:
        reasons.append("NO_VERIFIABLE_DENOMINATOR")
    if not classification_method:
        reasons.append("NO_CLASSIFICATION_METHOD")
    if not time_scope:
        reasons.append("NO_TIME_SCOPE")

    facet_group_counts = {
        facet: len({
            independence_roots[index]
            for index, source in enumerate(usable)
            if facet.casefold() in _text(source).casefold()
        })
        for facet in covered
    }
    has_repeated_sample_theme = any(count >= 3 for count in facet_group_counts.values())

    if missing_mandatory:
        reasons.append("MANDATORY_EVIDENCE_INCOMPLETE")
        level = "insufficient"
        allowed = ()
    elif "CORE_FACET_UNCOVERED" in reasons:
        level = "insufficient"
        allowed: tuple[str, ...] = ()
    elif aggregate_supported:
        level = "aggregate_supported"
        allowed = ("direct_fact", "individual_feedback", "sample_theme", "aggregate")
    elif has_repeated_sample_theme:
        level = "qualitative_sample"
        allowed = ("direct_fact", "individual_feedback", "sample_theme")
    else:
        level = "direct_only"
        allowed = ("direct_fact", "individual_feedback")

    return ReadinessResult(
        readiness_level=level,
        independent_source_count=independent_count,
        platform_count=len(platforms),
        covered_facets=covered,
        allowed_claim_types=allowed,
        reason_codes=tuple(dict.fromkeys(reasons)),
        policy_version=policy_version,
        has_verifiable_denominator=denominator,
    )


def _evaluate_capability_readiness(
    usable: Sequence[dict[str, Any]],
    *,
    section_kind: str,
    required_dimensions: Sequence[str],
    missing_mandatory: Sequence[str],
    policy_version: str,
) -> ReadinessResult:
    roots = _independence_roots(usable)
    platforms = {
        str(source.get("platform") or source.get("source_table") or "").strip()
        for source in usable
    }
    platforms.discard("")
    labels = set().union(*(_semantic_labels(source) for source in usable))
    required = tuple(str(item) for item in required_dimensions if str(item))
    reasons = []
    if missing_mandatory:
        reasons.append("MANDATORY_EVIDENCE_INCOMPLETE")
    missing_labels = [
        item
        for item in required
        if item in {
            "public_feedback",
            "qualitative_sentiment",
        }
        and not _dimension_covered(item, labels)
    ]
    if missing_labels:
        reasons.append("CORE_FACET_UNCOVERED")
    if reasons:
        level = "insufficient"
        allowed: tuple[str, ...] = ()
    else:
        level = "qualitative_sample" if len(set(roots)) >= 3 else "direct_only"
        allowed = ("direct_fact", "individual_feedback")
        if level == "qualitative_sample":
            allowed += ("sample_theme",)
        if section_kind == "heat_trend":
            allowed += ("aggregate",)
        if section_kind == "qualitative_sentiment" and any(
            _aggregate_supported(source) for source in usable
        ):
            level = "aggregate_supported"
            allowed += ("aggregate",)
    return ReadinessResult(
        readiness_level=level,
        independent_source_count=len(set(roots)),
        platform_count=len(platforms),
        covered_facets=tuple(sorted(labels)),
        allowed_claim_types=tuple(dict.fromkeys(allowed)),
        reason_codes=tuple(reasons),
        policy_version=policy_version,
        has_verifiable_denominator=any(
            bool(_DENOMINATOR_RE.search(_text(source))) for source in usable
        ),
    )


def _semantic_labels(source: Mapping[str, Any]) -> set[str]:
    labels = {
        str(item).strip()
        for item in source.get("matched_facets", ()) or ()
        if str(item).strip()
    }
    if (
        str(source.get("content_type") or "").casefold() == "comment"
        and source.get("parent_subject_verified") is True
        and str(source.get("parent_source_id") or "").strip()
    ):
        labels.add("public_feedback")
    labels.update(feedback_semantic_labels(source)[1:])
    if {"positive_feedback", "negative_feedback", "neutral_feedback"}.intersection(labels):
        labels.add("qualitative_sentiment")
    return labels


def _dimension_covered(dimension: str, labels: set[str]) -> bool:
    if dimension == "qualitative_sentiment":
        return bool(
            {"qualitative_sentiment", "positive_feedback", "negative_feedback", "neutral_feedback"}.intersection(labels)
        )
    return dimension in labels


def _aggregate_supported(source: Mapping[str, Any]) -> bool:
    text = _text(source)
    return bool(
        _DENOMINATOR_RE.search(text)
        and _CLASSIFICATION_METHOD_RE.search(text)
        and _TIME_SCOPE_RE.search(text)
    )
