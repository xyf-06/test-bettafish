"""Anchored query planning for Insight evidence search.

The planner expands coverage with deterministic facet queries while ensuring
every executed database topic keeps the immutable user topic anchor.
"""

import re
from typing import Iterable, List

from .topic_filter import _normalize


_APPLE_PHONE_FACETS = (
    "真实体验",
    "价格 吐槽",
    "续航",
    "发热",
    "信号",
    "换机",
    "学生 换机",
    "考研奖励",
    "暑假工 换机",
    "避雷",
    "值得买吗",
    "等等党",
)

_APPLE_PHONE_MODEL_FACETS = (
    "iPhone17 使用寿命",
    "iPhone17ProMax 续航",
    "17pm 换机",
    "iPhone18 等等党",
    "iPhone18ProMax 讨论",
)

_GENERIC_NOISE_TERMS = {
    "最新研究进展综述",
    "相关主题研究",
    "研究概述",
    "研究综述",
    "主题研究",
    "深度研究补充信息",
    "相关研究",
    "最新进展",
    "最近全网热议事件",
    "全网热议事件",
    "general overview",
    "general research overview",
}


def _dedupe_keep_order(values: Iterable[str]) -> List[str]:
    deduped: List[str] = []
    seen = set()
    for value in values:
        cleaned = re.sub(r"\s+", " ", str(value or "")).strip()
        if not cleaned:
            continue
        key = _normalize(cleaned)
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(cleaned)
    return deduped


def _is_apple_phone_topic(topic_anchor: str) -> bool:
    normalized = _normalize(topic_anchor)
    return "苹果手机" in normalized or "iphone" in normalized


def _primary_anchor(topic_anchor: str) -> str:
    if _is_apple_phone_topic(topic_anchor):
        return "苹果手机"
    return str(topic_anchor or "").strip()


def _contains_anchor(query: str, topic_anchor: str) -> bool:
    normalized_query = _normalize(query)
    normalized_anchor = _normalize(topic_anchor)
    if not normalized_query:
        return False

    if _is_apple_phone_topic(topic_anchor):
        return any(
            anchor in normalized_query
            for anchor in (
                "苹果手机",
                "iphone",
                "iphone17",
                "iphone18",
                "17pm",
                "18pm",
            )
        )

    return bool(normalized_anchor and normalized_anchor in normalized_query)


def _looks_generic(query: str) -> bool:
    normalized_query = _normalize(query)
    return not normalized_query or any(_normalize(term) in normalized_query for term in _GENERIC_NOISE_TERMS)


def anchor_query(query: str, topic_anchor: str) -> str:
    """Return a database search query that always carries the original topic."""

    cleaned = re.sub(r"\s+", " ", str(query or "")).strip()
    anchor = _primary_anchor(topic_anchor)

    if not anchor:
        return cleaned
    if not cleaned or _looks_generic(cleaned):
        return anchor
    if _contains_anchor(cleaned, topic_anchor):
        return cleaned
    return f"{anchor} {cleaned}"


def build_anchored_query_plan(
    generated_query: str,
    topic_anchor: str,
    optimized_keywords: Iterable[str] = (),
    max_queries: int = 12,
) -> List[str]:
    """Build bounded, evidence-search queries that are rich but not drifting."""

    max_queries = max(1, int(max_queries or 12))
    anchor = _primary_anchor(topic_anchor)
    candidates: List[str] = [
        anchor_query(generated_query, topic_anchor),
    ]

    candidates.extend(anchor_query(keyword, topic_anchor) for keyword in optimized_keywords or [])

    if _is_apple_phone_topic(topic_anchor):
        candidates.extend(f"{anchor} {facet}" for facet in _APPLE_PHONE_FACETS)
        candidates.extend(_APPLE_PHONE_MODEL_FACETS)

    candidates = [
        candidate
        for candidate in _dedupe_keep_order(candidates)
        if _contains_anchor(candidate, topic_anchor)
    ]
    return candidates[:max_queries]
