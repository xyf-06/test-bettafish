"""Topic boundary for the Query Engine evidence pipeline.

The contract is deliberately lightweight and deterministic.  It keeps the
user's subject and requested dimensions together so each section search can
reuse the same anchor without letting an LLM rewrite the task.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


_DIMENSIONS = (
    ("功能", "features"),
    ("配置", "features"),
    ("规格", "features"),
    ("不足", "limitations"),
    ("缺点", "limitations"),
    ("问题", "limitations"),
    ("反馈", "public_feedback"),
    ("评价", "public_feedback"),
    ("评论", "public_feedback"),
    ("口碑", "public_feedback"),
    ("趋势", "trend"),
    ("价格", "pricing"),
    ("销量", "market_performance"),
)


@dataclass(frozen=True)
class QueryContract:
    original_query: str
    topic: str
    topic_aliases: tuple[str, ...]
    analysis_dimensions: tuple[str, ...]

    @classmethod
    def from_query(cls, query: str) -> "QueryContract":
        original = str(query or "").strip()
        if not original:
            raise ValueError("query must not be empty")
        quoted = re.findall(r"[\"“‘']([^\"”’']+)[\"”’']", original)
        quoted_topic = quoted[0].strip() if quoted else ""
        if quoted_topic and any(marker in quoted_topic for marker, _ in _DIMENSIONS):
            topic = cls._derive_topic(quoted_topic)
        else:
            topic = quoted_topic or cls._derive_topic(original)
        aliases = []
        for value in (topic, *re.findall(r"[A-Za-z][A-Za-z0-9.+-]*|[\u4e00-\u9fff]{2,}", topic)):
            value = value.strip()
            if value and value not in aliases:
                aliases.append(value)
        dimensions = []
        for marker, dimension in _DIMENSIONS:
            if marker in original and dimension not in dimensions:
                dimensions.append(dimension)
        if not dimensions:
            dimensions.append("overview")
        return cls(original, topic, tuple(aliases), tuple(dimensions))

    @staticmethod
    def _derive_topic(query: str) -> str:
        value = re.sub(r"^(分析|研究|了解|请分析|请研究)\s*", "", query)
        value = re.sub(r"(以及|并且|同时|的大众反馈情况|的大众反馈|反馈情况|功能以及不足|功能和不足).*$", "", value)
        value = re.sub(
            r"(?:的)?(?:功能|配置|规格|不足|缺点|问题|反馈|评价|评论|口碑|趋势|价格|销量|features?|limitations?|feedback|reviews?).*$",
            "",
            value,
            flags=re.IGNORECASE,
        )
        value = re.sub(r"(最近|过去)?\s*\d+\s*(天|周|个月|年).*$", "", value)
        value = re.sub(r"[的之]\s*$", "", value)
        return value.strip(" ：:，,。．") or query

    def to_payload(self) -> dict[str, Any]:
        return {
            "original_query": self.original_query,
            "topic": self.topic,
            "topic_aliases": list(self.topic_aliases),
            "analysis_dimensions": list(self.analysis_dimensions),
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "QueryContract":
        return cls(
            original_query=str(payload["original_query"]),
            topic=str(payload["topic"]),
            topic_aliases=tuple(str(item) for item in payload.get("topic_aliases", [])),
            analysis_dimensions=tuple(str(item) for item in payload.get("analysis_dimensions", [])),
        )
