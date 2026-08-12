"""Immutable query contract for separating task prompts from search topics."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Tuple


CURRENT_CONTRACT_VERSION = 1


@dataclass(frozen=True)
class QueryContract:
    """Clean topic boundary derived once from the original user query.

    original_query is the full instruction for report planning and LLM context.
    topic/topic_aliases/facets are the only values that should anchor evidence search.
    """

    original_query: str
    topic: str
    topic_aliases: Tuple[str, ...] = field(default_factory=tuple)
    facets: Tuple[str, ...] = field(default_factory=tuple)
    platforms: Tuple[str, ...] = field(default_factory=tuple)
    date_range: Tuple[Tuple[str, Any], ...] = field(default_factory=tuple)
    contract_version: int = CURRENT_CONTRACT_VERSION
    contract_id: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "original_query", str(self.original_query or ""))
        object.__setattr__(self, "topic", _compact_spaces(self.topic))
        object.__setattr__(self, "topic_aliases", _dedupe(self.topic_aliases))
        object.__setattr__(self, "facets", _dedupe(self.facets))
        object.__setattr__(self, "platforms", _dedupe(self.platforms))
        object.__setattr__(self, "date_range", _normalize_date_range(self.date_range))
        object.__setattr__(self, "contract_version", int(self.contract_version))
        object.__setattr__(self, "contract_id", _contract_identity(self))

    @classmethod
    def from_query(cls, query: str) -> "QueryContract":
        text = str(query or "")
        text_lower = f" {text.lower()} "

        known = _match_known_entity(text, text_lower)
        if known:
            topic, aliases, default_facets = known
            return cls(
                original_query=text,
                topic=topic,
                topic_aliases=aliases,
                facets=_extract_facets(text, defaults=default_facets),
            )

        return cls(
            original_query=text,
            topic=_extract_core_topic(text),
            topic_aliases=(),
            facets=_extract_facets(text),
        )

    @classmethod
    def from_components(
        cls,
        *,
        original_query: str,
        topic: str,
        topic_aliases: Iterable[str] = (),
        facets: Iterable[str] = (),
        platforms: Iterable[str] = (),
        date_range: Optional[Mapping[str, Any]] = None,
        contract_version: int = CURRENT_CONTRACT_VERSION,
    ) -> "QueryContract":
        return cls(
            original_query=original_query,
            topic=topic,
            topic_aliases=tuple(topic_aliases or ()),
            facets=tuple(facets or ()),
            platforms=tuple(platforms or ()),
            date_range=_normalize_date_range(date_range),
            contract_version=contract_version,
        )

    def semantic_payload(self) -> Mapping[str, Any]:
        """Return the canonical semantic fields used to identify this contract."""

        return {
            "contract_version": self.contract_version,
            "topic": self.topic,
            "topic_aliases": sorted(value.casefold() for value in self.topic_aliases),
            "facets": sorted(value.casefold() for value in self.facets),
            "platforms": sorted(value.casefold() for value in self.platforms),
            "date_range": dict(self.date_range),
        }


def _normalize_date_range(value: Any) -> Tuple[Tuple[str, Any], ...]:
    if not value:
        return ()
    items = value.items() if isinstance(value, Mapping) else value
    return tuple(sorted((str(key), item) for key, item in items))


def _contract_identity(contract: QueryContract) -> str:
    canonical = json.dumps(
        contract.semantic_payload(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


_KNOWN_ENTITY_RULES = (
    {
        "triggers": ("詹记",),
        "topic": "詹记",
        "aliases": ("詹记桃酥", "詹记宫廷桃酥", "詹记糕点", "詹记食品"),
        "default_facets": ("新品", "上新", "新口味", "试吃", "评价", "价格", "口味", "反馈"),
    },
    {
        "triggers": ("瑞幸", "luckin"),
        "topic": "瑞幸咖啡",
        "aliases": ("瑞幸", "luckin", "Luckin Coffee"),
        "default_facets": ("新品", "上新", "价格", "评价", "口味", "反馈", "试喝"),
    },
    {
        "triggers": ("苹果手机", "iphone"),
        "topic": "苹果手机",
        "aliases": ("iPhone", "iPhone17", "iPhone18", "17pm", "18pm"),
        "default_facets": ("真实体验", "价格", "续航", "发热", "信号", "换机", "评价", "反馈"),
    },
    {
        "triggers": ("人工智能", "aigc", " ai "),
        "topic": "人工智能",
        "aliases": ("AI", "大模型", "生成式AI", "AIGC", "LLM"),
        "default_facets": ("趋势", "应用", "风险", "监管", "评价", "反馈"),
    },
)

_FACET_TERMS = (
    "购买体验",
    "新口味",
    "新品",
    "上新",
    "价格",
    "评价",
    "口味",
    "反馈",
    "反映",
    "试吃",
    "试喝",
    "排队",
    "包装",
    "影响",
    "趋势",
    "风险",
    "预警",
    "停运",
    "暴雨",
    "大风",
)

_TOPIC_SUFFIX_PATTERNS = (
    r"最近新出产品的内容以及大众反馈情况$",
    r"最近新出产品的内容和大众反映情况$",
    r"新品内容以及大众反馈情况$",
    r"新品反馈和价格评价情况$",
    r"新品反馈情况$",
    r"大众反馈情况$",
    r"大众反映情况$",
    r"舆情情况$",
    r"影响情况$",
    r"情况$",
    r"内容$",
    r"影响$",
    r"舆情$",
    r"分析$",
)


def _dedupe(values: Iterable[str]) -> Tuple[str, ...]:
    result = []
    seen = set()
    for value in values or ():
        cleaned = _compact_spaces(value)
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return tuple(result)


def _compact_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip(" ：:，,。.；;、")


def _extract_quoted_phrases(text: str) -> Tuple[str, ...]:
    phrases = []
    for pattern in (r"“([^”]{2,80})”", r'"([^"]{2,80})"', r"'([^']{2,80})'"):
        phrases.extend(match.group(1).strip() for match in re.finditer(pattern, text))
    return _dedupe(phrases)


def _strip_topic_suffixes(text: str) -> str:
    cleaned = _compact_spaces(text)
    changed = True
    while changed:
        changed = False
        for pattern in _TOPIC_SUFFIX_PATTERNS:
            next_value = re.sub(pattern, "", cleaned)
            next_value = _compact_spaces(next_value)
            if next_value != cleaned:
                cleaned = next_value
                changed = True
                break
    return cleaned


def _extract_facets(text: str, defaults: Iterable[str] = ()) -> Tuple[str, ...]:
    found = [facet for facet in _FACET_TERMS if facet in text]
    if "大众反馈" in text and "反馈" not in found:
        found.append("反馈")
    if "大众反映" in text and "反馈" not in found:
        found.append("反馈")
    return _dedupe([*found, *list(defaults or ())])


def _match_known_entity(
    text: str, text_lower: str
) -> Optional[Tuple[str, Tuple[str, ...], Tuple[str, ...]]]:
    for rule in _KNOWN_ENTITY_RULES:
        for trigger in rule["triggers"]:
            if trigger.isascii():
                matched = trigger.lower() in text_lower
            else:
                matched = trigger in text
            if matched:
                return (
                    str(rule["topic"]),
                    tuple(rule["aliases"]),
                    tuple(rule["default_facets"]),
                )
    return None


def _extract_core_topic(text: str) -> str:
    quoted = _extract_quoted_phrases(text)
    candidate = quoted[0] if quoted else _fallback_topic(text)
    candidate = re.sub(r"^(分析|研究|搜索|请分析|请研究|关于)", "", candidate)
    candidate = _strip_topic_suffixes(candidate)
    return candidate if 2 <= len(candidate) <= 30 else _fallback_topic(text)


def _fallback_topic(text: str) -> str:
    compact = _compact_spaces(text)
    compact = _strip_topic_suffixes(compact)
    return compact[:30]
