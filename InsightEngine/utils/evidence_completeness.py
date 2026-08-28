"""Deterministic coverage matrix for product and feedback research."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence, Tuple

from .evidence_admission import extract_explicit_markets, feedback_semantic_labels


COVERAGE_STATUSES = frozenset(
    {"covered", "partially_covered", "not_covered", "not_applicable"}
)
_AUTHORITATIVE_TYPES = frozenset(
    {"official_announcement", "official_product", "product_record"}
)
_PRODUCT_TERMS = (
    "新品", "上新", "上市", "推出", "发布", "回归", "限定", "新口味", "产品",
)
_ATTRIBUTE_TERMS = (
    "口味", "风味", "配料", "原料", "甜度", "香气", "规格", "售价", "价格",
    "容量", "颜色", "包装", "功能", "配置",
)
_FEEDBACK_TERMS = (
    "反馈", "评价", "口碑", "用户", "消费者", "网友", "试喝", "试吃", "体验",
    "回购", "推荐",
)
_POSITIVE_TERMS = (
    "好喝", "喜欢", "推荐", "满意", "惊喜", "浓郁", "清爽", "回购", "不错",
    "好评", "正面",
)
_NEGATIVE_TERMS = (
    "难喝", "不喜欢", "偏甜", "太甜", "价格偏高", "贵", "踩雷", "失望",
    "不会回购", "差评", "负面", "不足", "问题",
)
_PRODUCT_SECTION_TERMS = ("新品", "产品", "上新", "内容", "功能", "配置", "口味")
_FEEDBACK_SECTION_TERMS = ("反馈", "评价", "口碑", "体验", "正面", "负面", "不足")
_TIME_REQUEST_RE = re.compile(
    r"(?:\d{4}\s*年|\d{1,2}\s*月|最近|近\s*\d+\s*(?:天|周|月)|本月|上月|本周|上周)"
)
_DATE_TEXT_RE = re.compile(
    r"(?:\d{4}[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?|\d{1,2}月\d{1,2}日)"
)
_MARKET_MARKERS = {
    "cn_mainland": ("中国大陆", "大陆市场", "国内门店", "中国门店", "中国市场"),
    "tw": ("中国台湾", "台湾"),
    "us": ("美国", "北美", "united states"),
    "jp": ("日本", "japan"),
}
_TARGETED_FACETS = {
    "product_identity": "产品身份信息",
    "authoritative_launch_fact": "官方上新信息",
    "date": "官方上新日期",
    "market": "官方上市市场",
    "attributes": "新品属性配置",
    "positive_feedback": "正面用户反馈",
    "negative_feedback": "负面用户反馈",
}
_LIMITATIONS = {
    "product_identity": "产品身份信息证据不足，未生成结论。",
    "authoritative_launch_fact": "权威上新事实证据不足，未生成结论。",
    "date": "上新日期证据不足，未生成结论。",
    "market": "上市市场证据不足，未生成结论。",
    "attributes": "新品属性或配置信息证据不足，未生成结论。",
    "positive_feedback": "正面反馈证据不足，未生成结论。",
    "negative_feedback": "负面反馈证据不足，未生成结论。",
}
_ALLOWED_LIMITATIONS = frozenset(_LIMITATIONS.values())
_INSIGHT_TARGETED_FACETS = {
    "public_feedback": "真实用户反馈",
    "qualitative_sentiment": "明确正负面态度",
    "quantitative_sentiment": "情感统计口径",
    "heat_metrics": "互动热度指标",
    "time_trend": "带时间的热度样本",
    "platform_comparison": "多平台可比反馈",
    "controversy": "相反观点证据",
}
_INSIGHT_LIMITATIONS = {
    "positive_feedback": "正面反馈证据不足，未生成结论。",
    "negative_feedback": "负面反馈证据不足，未生成结论。",
    "quantitative_sentiment": "缺少可验证分母、分类方法或时间范围，未生成情感比例结论。",
    "time_trend": "带时间的热度样本不足，未生成趋势结论。",
}
_ALL_ALLOWED_LIMITATIONS = frozenset(
    (*_ALLOWED_LIMITATIONS, *_INSIGHT_LIMITATIONS.values())
)
_DENOMINATOR_RE = re.compile(r"(?:样本|总计|共|合计|统计).{0,20}\d+", re.I)
_CLASSIFICATION_RE = re.compile(r"(?:分类|编码|标注|口径|情感分析|正负面)", re.I)


@dataclass(frozen=True)
class CoverageDimension:
    name: str
    status: str
    evidence_refs: Tuple[str, ...] = ()
    reason_codes: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in COVERAGE_STATUSES:
            raise ValueError("invalid evidence coverage status")

    def as_prompt_payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "evidence_refs": list(self.evidence_refs),
            "reason_codes": list(self.reason_codes),
        }


@dataclass(frozen=True)
class EvidenceCompletenessResult:
    dimensions: Tuple[CoverageDimension, ...]
    missing_mandatory_dimensions: Tuple[str, ...]
    targeted_query_facets: Tuple[str, ...]
    scope_limitations: Tuple[str, ...]
    policy_version: str = "product-feedback-v1"

    def status_for(self, dimension: str) -> str:
        for item in self.dimensions:
            if item.name == dimension:
                return item.status
        raise KeyError(dimension)

    @property
    def reason_codes(self) -> Tuple[str, ...]:
        codes = []
        for name in self.missing_mandatory_dimensions:
            if name == "feedback":
                codes.append("FEEDBACK_NOT_COVERED")
            else:
                codes.append(f"{name.upper()}_NOT_COVERED")
        return tuple(codes)

    def as_prompt_payload(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "dimensions": [item.as_prompt_payload() for item in self.dimensions],
            "missing_mandatory_dimensions": list(self.missing_mandatory_dimensions),
            "scope_limitations": list(self.scope_limitations),
        }


def validated_scope_limitations(payload: Mapping[str, Any] | None) -> Tuple[str, ...]:
    """Accept only fixed evaluator-authored limitations for deterministic rendering."""
    if not payload:
        return ()
    if not isinstance(payload, Mapping):
        raise ValueError("evidence_completeness must be a mapping")
    if payload.get("policy_version") not in {
        "product-feedback-v1",
        "insight-capability-v1",
    }:
        raise ValueError("unsupported evidence completeness policy")
    limitations = payload.get("scope_limitations") or []
    if not isinstance(limitations, list) or not all(
        isinstance(item, str) for item in limitations
    ):
        raise ValueError("scope_limitations must be a string list")
    if any(item not in _ALL_ALLOWED_LIMITATIONS for item in limitations):
        raise ValueError("scope_limitations contains non-policy text")
    return _dedupe(limitations)


def evaluate_evidence_completeness(
    sources: Iterable[Mapping[str, Any]] | None,
    *,
    contract: Any,
    section_title: str = "",
    section_content: str = "",
    section_kind: str = "legacy",
    required_dimensions: Sequence[str] = (),
    optional_dimensions: Sequence[str] = (),
) -> EvidenceCompletenessResult:
    """Measure evidence coverage without treating retrieval absence as nonexistence."""

    if section_kind != "legacy":
        return _evaluate_insight_section(
            sources,
            section_kind=section_kind,
            required_dimensions=required_dimensions,
            optional_dimensions=optional_dimensions,
        )

    rows = tuple(source for source in (sources or ()) if isinstance(source, Mapping))
    topic_terms = _dedupe(
        (
            str(getattr(contract, "topic", "") or "").strip(),
            *(str(value).strip() for value in getattr(contract, "topic_aliases", ()) or ()),
        )
    )
    query_text = str(getattr(contract, "original_query", "") or "")
    facets = tuple(str(value) for value in getattr(contract, "facets", ()) or ())
    section_text = " ".join((section_title or "", section_content or "")).strip()
    section_has_product = _contains_any(section_text, _PRODUCT_SECTION_TERMS)
    section_has_feedback = _contains_any(section_text, _FEEDBACK_SECTION_TERMS)
    if section_text:
        product_requested = section_has_product
        feedback_requested = section_has_feedback
    else:
        product_requested = _contains_any(" ".join(facets), _PRODUCT_SECTION_TERMS)
        feedback_requested = _contains_any(" ".join(facets), _FEEDBACK_SECTION_TERMS)

    markets = extract_explicit_markets(query_text)
    date_range = dict(getattr(contract, "date_range", ()) or ())
    time_requested = bool(date_range) or bool(_TIME_REQUEST_RE.search(query_text))

    subject_rows = [row for row in rows if _has_subject(row, topic_terms)]
    official_launch = [
        row for row in subject_rows if _is_authoritative(row) and _is_launch(row)
    ]
    unofficial_launch = [
        row for row in subject_rows if not _is_authoritative(row) and _is_launch(row)
    ]
    official_date = [row for row in official_launch if _has_date(row)]
    unofficial_date = [row for row in unofficial_launch if _has_date(row)]
    official_market = [row for row in official_launch if _has_market(row, markets)]
    unofficial_market = [row for row in unofficial_launch if _has_market(row, markets)]
    official_attributes = [
        row for row in official_launch if _contains_any(_text(row), _ATTRIBUTE_TERMS)
    ]
    unofficial_attributes = [
        row
        for row in subject_rows
        if not _is_authoritative(row) and _contains_any(_text(row), _ATTRIBUTE_TERMS)
    ]
    feedback_rows = [
        row for row in subject_rows if not _is_authoritative(row) and _is_feedback(row)
    ]
    positive_rows = [
        row for row in feedback_rows if _contains_any(_body(row), _POSITIVE_TERMS)
    ]
    negative_rows = [
        row for row in feedback_rows if _contains_any(_body(row), _NEGATIVE_TERMS)
    ]

    dimensions = (
        _coverage("product_identity", subject_rows, ()),
        _coverage(
            "authoritative_launch_fact",
            official_launch,
            unofficial_launch,
            applicable=product_requested,
        ),
        _coverage(
            "date",
            official_date,
            unofficial_date,
            applicable=product_requested and time_requested,
        ),
        _coverage(
            "market",
            official_market,
            unofficial_market,
            applicable=product_requested and bool(markets),
        ),
        _coverage(
            "attributes",
            official_attributes,
            unofficial_attributes,
            applicable=product_requested,
        ),
        _coverage(
            "positive_feedback", positive_rows, (), applicable=feedback_requested
        ),
        _coverage(
            "negative_feedback", negative_rows, (), applicable=feedback_requested
        ),
    )
    status = {item.name: item.status for item in dimensions}

    missing_mandatory = []
    if status["product_identity"] != "covered":
        missing_mandatory.append("product_identity")
    if product_requested and status["authoritative_launch_fact"] != "covered":
        missing_mandatory.append("authoritative_launch_fact")
    if product_requested and time_requested and status["date"] != "covered":
        missing_mandatory.append("date")
    if product_requested and markets and status["market"] != "covered":
        missing_mandatory.append("market")
    if feedback_requested and not (
        status["positive_feedback"] == "covered"
        or status["negative_feedback"] == "covered"
    ):
        missing_mandatory.append("feedback")

    incomplete = [
        item.name
        for item in dimensions
        if item.status in {"partially_covered", "not_covered"}
    ]
    targeted = _dedupe(
        _TARGETED_FACETS[name]
        for name in incomplete
        if name in _TARGETED_FACETS
    )
    limitations = _dedupe(
        _LIMITATIONS[name] for name in incomplete if name in _LIMITATIONS
    )
    return EvidenceCompletenessResult(
        dimensions=dimensions,
        missing_mandatory_dimensions=tuple(missing_mandatory),
        targeted_query_facets=targeted,
        scope_limitations=limitations,
    )


def _evaluate_insight_section(
    sources: Iterable[Mapping[str, Any]] | None,
    *,
    section_kind: str,
    required_dimensions: Sequence[str],
    optional_dimensions: Sequence[str],
) -> EvidenceCompletenessResult:
    rows = tuple(source for source in (sources or ()) if isinstance(source, Mapping))
    labels = {id(row): _semantic_labels(row) for row in rows}
    feedback = [row for row in rows if "public_feedback" in labels[id(row)]]
    positive = [row for row in feedback if "positive_feedback" in labels[id(row)]]
    negative = [row for row in feedback if "negative_feedback" in labels[id(row)]]
    neutral = [row for row in feedback if "neutral_feedback" in labels[id(row)]]
    sentiment = _dedupe_rows((*positive, *negative, *neutral))
    controversy_sources = _dedupe_rows((*positive, *negative))
    controversy = controversy_sources if (
        positive
        and negative
        and len({_source_ref(row) for row in controversy_sources}) >= 2
    ) else []
    timed_metrics = [
        row
        for row in rows
        if _has_engagement(row) and _has_date(row)
    ]
    dated_values = {
        str(row.get("published_date") or "")[:10]
        for row in timed_metrics
        if str(row.get("published_date") or "").strip()
    }
    platforms = {
        str(row.get("platform") or row.get("source_table") or "").strip()
        for row in feedback
    }
    platforms.discard("")
    aggregate = [row for row in feedback if _aggregate_supported(row)]

    evidence_by_dimension = {
        "public_feedback": feedback,
        "qualitative_sentiment": list(sentiment),
        "positive_feedback": positive,
        "negative_feedback": negative,
        "quantitative_sentiment": aggregate,
        "heat_metrics": timed_metrics,
        "time_trend": timed_metrics if len(dated_values) >= 2 else [],
        "platform_comparison": feedback if len(platforms) >= 2 else [],
        "controversy": controversy,
    }
    required = tuple(dict.fromkeys(str(item) for item in required_dimensions if str(item)))
    optional = tuple(dict.fromkeys(str(item) for item in optional_dimensions if str(item)))
    dimensions = tuple(
        _coverage(name, evidence_by_dimension.get(name, ()), ())
        for name in (*required, *optional)
    )
    status = {item.name: item.status for item in dimensions}
    missing = tuple(name for name in required if status.get(name) != "covered")
    incomplete_optional = tuple(
        name for name in optional if status.get(name) != "covered"
    )
    targeted = _dedupe(
        _INSIGHT_TARGETED_FACETS[name]
        for name in (*missing, *incomplete_optional)
        if name in _INSIGHT_TARGETED_FACETS
    )
    limitations = _dedupe(
        _INSIGHT_LIMITATIONS[name]
        for name in incomplete_optional
        if name in _INSIGHT_LIMITATIONS
    )
    return EvidenceCompletenessResult(
        dimensions=dimensions,
        missing_mandatory_dimensions=missing,
        targeted_query_facets=targeted,
        scope_limitations=limitations,
        policy_version="insight-capability-v1",
    )


def _semantic_labels(source: Mapping[str, Any]) -> set[str]:
    labels = {
        str(item).strip()
        for item in source.get("matched_facets", ()) or ()
        if str(item).strip()
    }
    content_type = str(source.get("content_type") or "").strip().casefold()
    if (
        content_type == "comment"
        and source.get("parent_subject_verified") is True
        and str(source.get("parent_source_id") or "").strip()
    ):
        labels.add("public_feedback")
    labels.update(feedback_semantic_labels(source)[1:])
    return labels


def _dedupe_rows(rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    result = []
    seen = set()
    for row in rows:
        identity = _source_ref(row)
        if identity not in seen:
            seen.add(identity)
            result.append(row)
    return result


def _has_engagement(source: Mapping[str, Any]) -> bool:
    engagement = source.get("engagement") or {}
    if not isinstance(engagement, Mapping):
        return False
    return any(
        isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
        for value in engagement.values()
    )


def _aggregate_supported(source: Mapping[str, Any]) -> bool:
    text = _text(source)
    return bool(
        _DENOMINATOR_RE.search(text)
        and _CLASSIFICATION_RE.search(text)
        and _DATE_TEXT_RE.search(text)
    )


def _coverage(
    name: str,
    strong: Sequence[Mapping[str, Any]],
    partial: Sequence[Mapping[str, Any]],
    *,
    applicable: bool = True,
) -> CoverageDimension:
    if not applicable:
        return CoverageDimension(name, "not_applicable")
    if strong:
        return CoverageDimension(name, "covered", _refs(strong))
    if partial:
        return CoverageDimension(
            name,
            "partially_covered",
            _refs(partial),
            (_reason_code(name, "partially_covered"),),
        )
    return CoverageDimension(
        name,
        "not_covered",
        reason_codes=(_reason_code(name, "not_covered"),),
    )


def _reason_code(name: str, status: str) -> str:
    suffix = "PARTIALLY_COVERED" if status == "partially_covered" else "NOT_COVERED"
    return f"{name.upper()}_{suffix}"


def _text(source: Mapping[str, Any]) -> str:
    return " ".join(
        str(source.get(field) or "")
        for field in ("title", "content", "raw_content", "url", "author")
    )


def _body(source: Mapping[str, Any]) -> str:
    return " ".join(
        str(source.get(field) or "")
        for field in ("title", "content", "raw_content")
    )


def _contains_any(text: str, terms: Sequence[str]) -> bool:
    folded = str(text or "").casefold()
    return any(str(term).casefold() in folded for term in terms)


def _has_subject(source: Mapping[str, Any], topic_terms: Sequence[str]) -> bool:
    text = _text(source).casefold()
    return bool(topic_terms) and any(term.casefold() in text for term in topic_terms)


def _is_authoritative(source: Mapping[str, Any]) -> bool:
    return str(source.get("content_type") or "").strip().casefold() in _AUTHORITATIVE_TYPES


def _is_launch(source: Mapping[str, Any]) -> bool:
    return _contains_any(_body(source), _PRODUCT_TERMS)


def _is_feedback(source: Mapping[str, Any]) -> bool:
    return _contains_any(_body(source), _FEEDBACK_TERMS)


def _has_date(source: Mapping[str, Any]) -> bool:
    if str(source.get("published_date") or "").strip():
        return True
    return bool(_DATE_TEXT_RE.search(_body(source)))


def _has_market(source: Mapping[str, Any], markets: Sequence[str]) -> bool:
    if not markets:
        return False
    text = _text(source).casefold()
    return any(
        any(marker.casefold() in text for marker in _MARKET_MARKERS.get(market, ()))
        for market in markets
    )


def _refs(sources: Sequence[Mapping[str, Any]]) -> Tuple[str, ...]:
    return _dedupe(_source_ref(source) for source in sources)


def _source_ref(source: Mapping[str, Any]) -> str:
    for field in ("evidence_key", "citation_id", "evidence_id", "source_id", "url"):
        value = str(source.get(field) or "").strip()
        if value:
            return value
    return "unidentified-source"


def _dedupe(values: Iterable[str]) -> Tuple[str, ...]:
    result = []
    seen = set()
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)
