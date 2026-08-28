"""Capability-aware section planning for InsightEngine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence, Tuple


INSIGHT_SECTION_KINDS = frozenset(
    {
        "public_feedback",
        "qualitative_sentiment",
        "heat_trend",
        "platform_comparison",
        "controversy",
    }
)


@dataclass(frozen=True)
class InsightSectionSpec:
    section_id: str
    section_kind: str
    priority: int
    title: str
    research_questions: Tuple[str, ...]
    required_dimensions: Tuple[str, ...]
    optional_dimensions: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.section_kind not in INSIGHT_SECTION_KINDS:
            raise ValueError("unsupported Insight section kind")
        if not self.section_id or not self.title or not self.research_questions:
            raise ValueError("Insight section identity, title, and questions are required")
        if type(self.priority) is not int:
            raise ValueError("Insight section priority must be an integer")

    def to_dict(self) -> dict:
        return {
            "section_id": self.section_id,
            "section_kind": self.section_kind,
            "priority": self.priority,
            "title": self.title,
            "research_questions": list(self.research_questions),
            "required_dimensions": list(self.required_dimensions),
            "optional_dimensions": list(self.optional_dimensions),
        }


_SECTIONS = {
    "public_feedback": InsightSectionSpec(
        "insight_public_feedback",
        "public_feedback",
        100,
        "可验证的公众反馈",
        (
            "用户对实际体验提出了哪些可验证评价？",
            "哪些优点或不足在独立反馈中被明确提及？",
        ),
        ("public_feedback",),
        ("positive_feedback", "negative_feedback"),
    ),
    "qualitative_sentiment": InsightSectionSpec(
        "insight_qualitative_sentiment",
        "qualitative_sentiment",
        90,
        "用户态度与定性情感",
        (
            "证据中有哪些明确的正面、负面或中性态度？",
            "当前证据支持定性观察还是定量统计？",
        ),
        ("qualitative_sentiment",),
        ("quantitative_sentiment",),
    ),
    "heat_trend": InsightSectionSpec(
        "insight_heat_trend",
        "heat_trend",
        80,
        "讨论热度与时间趋势",
        (
            "可核验互动指标在指定时间范围内如何变化？",
            "哪些时间点出现了明确的讨论变化？",
        ),
        ("heat_metrics",),
        ("time_trend",),
    ),
    "platform_comparison": InsightSectionSpec(
        "insight_platform_comparison",
        "platform_comparison",
        70,
        "平台反馈差异",
        (
            "至少两个平台分别出现了哪些可比较的反馈主题？",
            "平台差异是否有足够样本支持？",
        ),
        ("platform_comparison",),
    ),
    "controversy": InsightSectionSpec(
        "insight_controversy",
        "controversy",
        60,
        "主要争议与观点分歧",
        (
            "证据中存在哪些明确且不同的观点？",
            "争议双方各自由哪些原始反馈支持？",
        ),
        ("controversy",),
    ),
}

_FEEDBACK_TERMS = ("反馈", "反映", "评价", "口碑", "体验", "消费者", "用户")
_SENTIMENT_TERMS = ("情感", "情绪", "态度", "正面", "负面", "中性", "好评", "差评")
_HEAT_TERMS = ("热度", "声量", "趋势", "走势", "传播量", "讨论量")
_PLATFORM_TERMS = ("平台差异", "平台对比", "跨平台", "各平台", "渠道差异")
_CONTROVERSY_TERMS = ("争议", "分歧", "质疑", "对立观点", "不同观点")


def _intent_text(contract) -> str:
    return " ".join(
        (
            str(getattr(contract, "original_query", "") or ""),
            *(str(item) for item in getattr(contract, "facets", ()) or ()),
        )
    ).casefold()


def _contains_any(text: str, terms: Iterable[str]) -> bool:
    return any(term.casefold() in text for term in terms)


def build_candidate_sections(contract) -> Tuple[InsightSectionSpec, ...]:
    text = _intent_text(contract)
    kinds = []
    feedback = _contains_any(text, _FEEDBACK_TERMS)
    if feedback:
        kinds.extend(("public_feedback", "qualitative_sentiment"))
    elif _contains_any(text, _SENTIMENT_TERMS):
        kinds.append("qualitative_sentiment")
    if _contains_any(text, _HEAT_TERMS):
        kinds.append("heat_trend")
    platforms = tuple(getattr(contract, "platforms", ()) or ())
    if len(platforms) >= 2 or _contains_any(text, _PLATFORM_TERMS):
        kinds.append("platform_comparison")
    if _contains_any(text, _CONTROVERSY_TERMS):
        kinds.append("controversy")
    return tuple(_SECTIONS[kind] for kind in dict.fromkeys(kinds))


def select_sections(
    contract,
    max_paragraphs: int,
    *,
    candidates: Sequence[InsightSectionSpec] | None = None,
) -> Tuple[InsightSectionSpec, ...]:
    if type(max_paragraphs) is not int or max_paragraphs <= 0:
        raise ValueError("max_paragraphs must be a positive integer")
    values = tuple(candidates) if candidates is not None else build_candidate_sections(contract)
    if not all(isinstance(item, InsightSectionSpec) for item in values):
        raise ValueError("candidates must contain InsightSectionSpec values")
    unique = {item.section_id: item for item in values}
    return tuple(
        sorted(unique.values(), key=lambda item: (-item.priority, item.section_id))[
            :max_paragraphs
        ]
    )


__all__ = [
    "INSIGHT_SECTION_KINDS",
    "InsightSectionSpec",
    "build_candidate_sections",
    "select_sections",
]
