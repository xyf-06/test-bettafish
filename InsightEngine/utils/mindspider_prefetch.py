"""Realtime MindSpider keyword helpers for InsightEngine.

This module derives short, topic-anchored crawl keywords. It deliberately does
not read prior reports or ask an LLM to extract keywords.
"""

import re
from typing import Iterable, List

from .query_contract import QueryContract


def _dedupe(values: Iterable[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for value in values or ():
        text = _compact_spaces(value)
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
    return result


def _compact_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip(" ：:，,。.；;、")


def build_realtime_keywords(query: str, max_keywords: int = 10) -> List[str]:
    """Build explicit crawl keywords anchored to the user's immutable topic contract."""

    query = (query or "").strip()
    if not query:
        return []

    contract = QueryContract.from_query(query)
    topic = contract.topic or _compact_spaces(query)[:30]
    aliases = list(contract.topic_aliases or ())
    facets = list(contract.facets or ())

    candidates: List[str] = [topic]
    candidates.extend(aliases[:3])
    for facet in facets[:5]:
        candidates.append(f"{topic} {facet}")
    for alias in aliases[:2]:
        for facet in facets[:3]:
            candidates.append(f"{alias} {facet}")

    if "台风" in topic:
        candidates.extend(
            [
                f"{topic} 预警",
                f"{topic} 防汛防台",
                f"{topic} 暴雨",
                f"{topic} 大风",
                f"{topic} 停运",
            ]
        )
    if "上海" in topic and "台风" in topic:
        candidates.append("上海 台风")

    try:
        limit = int(max_keywords)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, limit)

    clean_candidates = [
        _compact_spaces(candidate)
        for candidate in candidates
        if "\n" not in str(candidate) and len(_compact_spaces(candidate)) <= 30
    ]
    return _dedupe(clean_candidates)[:limit]
