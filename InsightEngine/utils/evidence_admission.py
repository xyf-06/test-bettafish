"""Deterministic admission policy before evidence enters an Insight catalog."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Tuple

from .topic_filter import body_matches_subject


_PRODUCT_TERMS = (
    "新品",
    "上新",
    "上市",
    "新口味",
    "菜单",
    "饮品",
    "拿铁",
    "星冰乐",
    "咖啡",
    "风味",
    "回归",
    "限定",
    "试喝",
)
_FEEDBACK_TERMS = (
    "反馈",
    "评价",
    "口味",
    "好喝",
    "难喝",
    "偏甜",
    "价格",
    "试喝",
    "种草",
    "踩雷",
    "喜欢",
    "不喜欢",
    "推荐",
)
_POSITIVE_TERMS = (
    "好喝", "喜欢", "推荐", "满意", "惊喜", "浓郁", "清爽", "回购", "不错", "好评",
)
_NEGATIVE_TERMS = (
    "难喝", "不喜欢", "不太喜欢", "偏甜", "太甜", "价格偏高", "贵", "踩雷", "失望", "不会回购", "不会推荐", "差评", "不足", "问题", "信号差", "体验差", "服务差",
)
_NEUTRAL_TERMS = ("一般", "中规中矩", "还行", "普通", "无感", "中性", "没感觉", "尚可")
_PUBLIC_OPINION_TERMS = (
    "反馈", "评价", "口碑", "体验", "我觉得", "我认为", "个人感觉", "试过", "喝过",
    "好喝", "难喝", "偏甜", "太甜", "踩雷", "喜欢", "不喜欢", "推荐", "回购",
    "满意", "失望", "贵", "一般", "中规中矩", "还行", "无感", "信号差", "体验差", "服务差",
)
_PROMOTIONAL_FACT_TERMS = ("官方", "上市", "发布", "推出", "首发", "售价", "定价", "产品参数", "配置")
_COMMENT_AD_TERMS = (
    "加微信",
    "私聊购买",
    "代购",
    "返利",
    "刷单",
    "联系方式",
)
_AUTHORITATIVE_PRODUCT_TYPES = frozenset(
    {"official_announcement", "official_product", "product_record"}
)
_PUBLIC_FEEDBACK_TYPES = frozenset(
    {"comment", "post", "note", "video", "content", "answer", "review"}
)
_MAINLAND_MARKERS = (
    "中国大陆",
    "大陆市场",
    "国内门店",
    "中国门店",
    "starbucks.com.cn",
)
_TAIWAN_MARKERS = ("中国台湾", "台湾", "starbucks.com.tw")
_US_MARKERS = ("美国", "北美", "united states", "starbucks.com/")
_JAPAN_MARKERS = ("日本", "japan", "starbucks.co.jp")
_TAG_RE = re.compile(r"(?:^|\s)#[^\s#]+")
_SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class EvidenceAdmissionDecision:
    accepted: bool
    reason_codes: Tuple[str, ...]
    matched_facets: Tuple[str, ...]


class EvidenceAdmissionPolicy:
    """Require subject plus evidence-bearing facets and explicit scope constraints."""

    def __init__(self, contract: Any) -> None:
        self.contract = contract
        topic = str(getattr(contract, "topic", "") or "").strip()
        aliases = tuple(getattr(contract, "topic_aliases", ()) or ())
        self.subject_terms = _dedupe((topic, *aliases))
        facets = tuple(getattr(contract, "facets", ()) or ())
        self.required_facet_groups = _requested_groups(facets)
        self.markets = extract_explicit_markets(
            str(getattr(contract, "original_query", "") or "")
        )
        self.date_range = dict(getattr(contract, "date_range", ()) or ())

    def evaluate(self, evidence: Mapping[str, Any]) -> EvidenceAdmissionDecision:
        if not isinstance(evidence, Mapping):
            return EvidenceAdmissionDecision(False, ("CONTENT_INVALID",), ())
        text = _evidence_text(evidence)
        normalized = _normalize(text)
        reasons = []
        content_type = str(evidence.get("content_type") or "").strip().lower()
        substantive = _substantive_body(evidence)
        verified_comment = _verified_parent_binding(evidence) and substantive
        subject_match = body_matches_subject(text, self.contract)
        if not subject_match and not verified_comment:
            reasons.append("SUBJECT_MISSING")

        matched = []
        product_match = any(_normalize(term) in normalized for term in _PRODUCT_TERMS)
        feedback_match = any(_normalize(term) in normalized for term in _FEEDBACK_TERMS)
        if product_match or (
            content_type in _AUTHORITATIVE_PRODUCT_TYPES and _substantive_body(evidence)
        ):
            matched.append("新品")
        feedback_labels = feedback_semantic_labels(evidence)
        if feedback_match or verified_comment or feedback_labels:
            matched.extend(feedback_labels)

        if self.required_facet_groups and not any(
            group in matched for group in self.required_facet_groups
        ):
            reasons.append("FACET_MISSING")
        if not substantive:
            reasons.append("CONTENT_TOO_WEAK")

        if self.markets and not _market_matches(normalized, self.markets):
            reasons.append("MARKET_MISMATCH")
        date_reason = _date_reason(evidence.get("published_date"), self.date_range)
        if date_reason:
            reasons.append(date_reason)

        unique_reasons = _dedupe(reasons)
        return EvidenceAdmissionDecision(
            accepted=not unique_reasons,
            reason_codes=unique_reasons,
            matched_facets=_dedupe(matched),
        )


def feedback_semantic_labels(evidence: Mapping[str, Any]) -> Tuple[str, ...]:
    """Classify feedback polarity without matching positive terms inside negations."""

    if not isinstance(evidence, Mapping):
        return ()
    body = " ".join(
        str(evidence.get(field) or "")
        for field in ("title", "content", "raw_content")
    )
    normalized = _normalize(body)
    content_type = str(evidence.get("content_type") or "").strip().casefold()
    verified_comment = _verified_parent_binding(evidence) and _substantive_body(evidence)
    direct_comment = content_type in {"comment", "review", "answer"}
    opinion_match = any(
        _normalize(term) in normalized for term in _PUBLIC_OPINION_TERMS
    )
    promotional = any(
        _normalize(term) in normalized for term in _PROMOTIONAL_FACT_TERMS
    )
    strong_opinion = any(
        _normalize(term) in normalized
        for term in (*_POSITIVE_TERMS, *_NEGATIVE_TERMS, "我觉得", "我认为", "个人感觉")
    )
    explicit_feedback = (
        content_type in _PUBLIC_FEEDBACK_TYPES
        and _substantive_body(evidence)
        and (direct_comment or opinion_match)
        and not (promotional and not direct_comment and not strong_opinion)
    )
    if not verified_comment and not explicit_feedback:
        return ()
    negative_terms = tuple(_normalize(term) for term in _NEGATIVE_TERMS)
    negative = any(term in normalized for term in negative_terms)
    positive_text = normalized
    for term in sorted(negative_terms, key=len, reverse=True):
        positive_text = positive_text.replace(term, " ")
    positive = any(
        _normalize(term) in positive_text for term in _POSITIVE_TERMS
    )
    labels = ["反馈", "public_feedback"]
    if positive:
        labels.append("positive_feedback")
    if negative:
        labels.append("negative_feedback")
    neutral = any(_normalize(term) in normalized for term in _NEUTRAL_TERMS)
    if neutral and not positive and not negative:
        labels.append("neutral_feedback")
    return tuple(labels)


def extract_explicit_markets(query: str) -> Tuple[str, ...]:
    normalized = _normalize(query)
    markets = []
    if any(marker in normalized for marker in ("中国大陆", "大陆", "国内")):
        markets.append("cn_mainland")
    if "台湾" in normalized and "中国大陆" not in normalized:
        markets.append("tw")
    if any(marker in normalized for marker in ("美国", "北美")):
        markets.append("us")
    if "日本" in normalized:
        markets.append("jp")
    return _dedupe(markets)


def _requested_groups(facets: Tuple[str, ...]) -> Tuple[str, ...]:
    groups = []
    for facet in facets:
        normalized = _normalize(facet)
        if any(_normalize(term) in normalized or normalized in _normalize(term) for term in _PRODUCT_TERMS):
            groups.append("新品")
        if any(_normalize(term) in normalized or normalized in _normalize(term) for term in _FEEDBACK_TERMS):
            groups.append("反馈")
    return _dedupe(groups)


def _evidence_text(evidence: Mapping[str, Any]) -> str:
    return " ".join(
        str(evidence.get(field) or "")
        for field in ("title", "content", "raw_content", "url", "author")
    )


def _substantive_body(evidence: Mapping[str, Any]) -> bool:
    body = " ".join(
        str(evidence.get(field) or "") for field in ("title", "content", "raw_content")
    )
    without_tags = _TAG_RE.sub(" ", body)
    meaningful = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", without_tags)
    normalized = _normalize(body)
    if (
        str(evidence.get("content_type") or "").strip().lower() == "comment"
        and any(_normalize(term) in normalized for term in _COMMENT_AD_TERMS)
    ):
        return False
    minimum = (
        3
        if str(evidence.get("content_type") or "").strip().lower() == "comment"
        else 6
    )
    return len(meaningful) >= minimum


def _verified_parent_binding(evidence: Mapping[str, Any]) -> bool:
    return (
        str(evidence.get("content_type") or "").strip().lower() == "comment"
        and evidence.get("parent_subject_verified") is True
        and bool(str(evidence.get("source_id") or "").strip())
        and bool(str(evidence.get("parent_source_id") or "").strip())
        and bool(str(evidence.get("parent_source_table") or "").strip())
    )


def _market_matches(text: str, markets: Tuple[str, ...]) -> bool:
    detected = set()
    if any(_normalize(marker) in text for marker in _TAIWAN_MARKERS):
        detected.add("tw")
    if any(_normalize(marker) in text for marker in _MAINLAND_MARKERS):
        detected.add("cn_mainland")
    if any(_normalize(marker) in text for marker in _US_MARKERS):
        detected.add("us")
    if any(_normalize(marker) in text for marker in _JAPAN_MARKERS):
        detected.add("jp")
    return bool(detected.intersection(markets))


def _date_reason(value: Any, date_range: Mapping[str, Any]) -> str:
    start = date_range.get("start_date") or date_range.get("start")
    end = date_range.get("end_date") or date_range.get("end")
    if not start and not end:
        return ""
    if not value:
        return "DATE_MISSING"
    try:
        published = date.fromisoformat(str(value)[:10])
        if start and published < date.fromisoformat(str(start)[:10]):
            return "DATE_OUT_OF_RANGE"
        if end and published > date.fromisoformat(str(end)[:10]):
            return "DATE_OUT_OF_RANGE"
    except ValueError:
        return "DATE_INVALID"
    return ""


def _normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKC", "" if value is None else str(value))
    return _SPACE_RE.sub(" ", text).strip().casefold()


def _dedupe(values) -> Tuple[str, ...]:
    result = []
    seen = set()
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)
