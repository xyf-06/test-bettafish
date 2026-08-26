"""Immutable query contract for separating task prompts from search topics."""

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Tuple


CURRENT_CONTRACT_VERSION = 1


class _FrozenMapping(tuple):
    __slots__ = ()


class _FrozenSequence(tuple):
    __slots__ = ()


class QueryContractAmbiguousError(ValueError):
    """Raised when a free-text query has no unique topic boundary."""

    code = "QUERY_CONTRACT_AMBIGUOUS"

    def __init__(self) -> None:
        super().__init__(
            f"{self.code}: 无法唯一识别研究主题；请按“主题仅限 XX”明确提供主题，"
            "或直接传入 query_contract"
        )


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
        if not isinstance(self.original_query, str):
            raise ValueError("QueryContract original_query must be a string")
        if not isinstance(self.topic, str) or not _compact_spaces(self.topic):
            raise ValueError("QueryContract topic must be a non-empty string")
        object.__setattr__(self, "topic", _compact_spaces(self.topic))
        object.__setattr__(
            self,
            "topic_aliases",
            _dedupe(
                _validate_string_collection(self.topic_aliases, "topic_aliases")
            ),
        )
        object.__setattr__(
            self,
            "facets",
            _dedupe(_validate_string_collection(self.facets, "facets")),
        )
        object.__setattr__(
            self,
            "platforms",
            _dedupe(_validate_string_collection(self.platforms, "platforms")),
        )
        object.__setattr__(self, "date_range", _normalize_date_range(self.date_range))
        if type(self.contract_version) is not int:
            raise ValueError("QueryContract contract_version must be an integer")
        if self.contract_version != CURRENT_CONTRACT_VERSION:
            raise ValueError(
                "QueryContract contract_version must be the supported integer "
                f"{CURRENT_CONTRACT_VERSION}"
            )
        object.__setattr__(self, "contract_id", _contract_identity(self))

    @classmethod
    def from_query(cls, query: str) -> "QueryContract":
        text = str(query or "")

        explicit_boundary = _extract_explicit_boundary(text)
        if explicit_boundary:
            topic, boundary_aliases = explicit_boundary
            enrichment = _match_known_entity(topic, f" {topic.lower()} ")
            known_aliases = enrichment[1] if enrichment else ()
            default_facets = enrichment[2] if enrichment else ()
            aliases = _dedupe((*boundary_aliases, *known_aliases))
            return cls(
                original_query=text,
                topic=topic,
                topic_aliases=tuple(
                    alias for alias in aliases if alias.casefold() != topic.casefold()
                ),
                facets=_extract_facets(text, defaults=default_facets),
            )

        topic = _extract_core_topic(text)
        enrichment = _match_known_entity(topic, f" {topic.lower()} ")
        if enrichment:
            known_topic, aliases, default_facets = enrichment
            return cls(
                original_query=text,
                topic=known_topic,
                topic_aliases=aliases,
                facets=_extract_facets(text, defaults=default_facets),
            )

        return cls(
            original_query=text,
            topic=topic,
            topic_aliases=_extract_topic_aliases(topic),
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
            topic_aliases=topic_aliases,
            facets=facets,
            platforms=platforms,
            date_range=date_range,
            contract_version=contract_version,
        )

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "QueryContract":
        """Rebuild a contract from its JSON-safe payload and verify its identity."""

        if not isinstance(payload, Mapping):
            raise ValueError("QueryContract payload must be a mapping")
        required_fields = {
            "contract_id",
            "contract_version",
            "original_query",
            "topic",
            "topic_aliases",
            "facets",
            "platforms",
            "date_range",
        }
        missing = sorted(required_fields.difference(payload))
        if missing:
            raise ValueError(
                f"QueryContract payload missing required fields: {', '.join(missing)}"
            )
        if not isinstance(payload["contract_id"], str):
            raise ValueError("QueryContract contract_id must be a string")
        if not isinstance(payload["original_query"], str):
            raise ValueError("QueryContract original_query must be a string")
        if not isinstance(payload["topic"], str) or not _compact_spaces(
            payload["topic"]
        ):
            raise ValueError("QueryContract topic must be a non-empty string")
        for field_name in ("topic_aliases", "facets", "platforms"):
            field_value = payload[field_name]
            if not isinstance(field_value, list) or not all(
                isinstance(item, str) for item in field_value
            ):
                raise ValueError(
                    f"QueryContract {field_name} must be an array of strings"
                )
        version = payload["contract_version"]
        if type(version) is not int or version != CURRENT_CONTRACT_VERSION:
            raise ValueError(
                "QueryContract contract_version must be the supported integer "
                f"{CURRENT_CONTRACT_VERSION}"
            )
        if not isinstance(payload["date_range"], Mapping):
            raise ValueError("QueryContract date_range must be a mapping")

        contract = cls.from_components(
            original_query=payload["original_query"],
            topic=payload["topic"],
            topic_aliases=payload["topic_aliases"],
            facets=payload["facets"],
            platforms=payload["platforms"],
            date_range=payload["date_range"],
            contract_version=payload["contract_version"],
        )
        if str(payload["contract_id"]) != contract.contract_id:
            raise ValueError("QueryContract contract_id mismatch")
        return contract

    def to_payload(self) -> dict:
        """Return every contract field using JSON-safe collection types."""

        return {
            "contract_id": self.contract_id,
            "contract_version": self.contract_version,
            "original_query": self.original_query,
            "topic": self.topic,
            "topic_aliases": list(self.topic_aliases),
            "facets": list(self.facets),
            "platforms": list(self.platforms),
            "date_range": _restore_json_value(dict(self.date_range)),
        }

    def to_filter_payload(self) -> dict:
        """Return the contract fields used to filter evidence."""

        return {
            "contract_id": self.contract_id,
            "contract_version": self.contract_version,
            "original_query": self.original_query,
            "topic": self.topic,
            "topic_aliases": list(self.topic_aliases),
            "facets": list(self.facets),
        }

    def semantic_payload(self) -> Mapping[str, Any]:
        """Return the canonical semantic fields used to identify this contract."""

        return {
            "contract_version": self.contract_version,
            "topic": self.topic,
            "topic_aliases": sorted(value.casefold() for value in self.topic_aliases),
            "facets": sorted(value.casefold() for value in self.facets),
            "platforms": sorted(value.casefold() for value in self.platforms),
            "date_range": _restore_json_value(dict(self.date_range)),
        }


def _normalize_date_range(value: Any) -> Tuple[Tuple[str, Any], ...]:
    if value is None or value == ():
        return ()
    if isinstance(value, Mapping):
        items = value.items()
    elif isinstance(value, tuple) and all(
        isinstance(item, tuple) and len(item) == 2 for item in value
    ):
        items = value
    else:
        raise ValueError("QueryContract date_range must be a mapping")
    normalized = []
    seen_keys = set()
    for key, item in items:
        if not isinstance(key, str):
            raise ValueError("QueryContract date_range keys must be strings")
        if key in seen_keys:
            raise ValueError(
                f"QueryContract date_range contains duplicate key: {key}"
            )
        seen_keys.add(key)
        normalized.append(
            (key, _normalize_json_value(item, path=f"date_range.{key}"))
        )
    return tuple(sorted(normalized))


def _validate_string_collection(value: Any, field_name: str) -> Tuple[str, ...]:
    if value is None or isinstance(
        value, (str, bytes, bytearray, Mapping)
    ):
        raise ValueError(
            f"QueryContract {field_name} must be an iterable of strings"
        )
    try:
        values = tuple(value)
    except TypeError as exc:
        raise ValueError(
            f"QueryContract {field_name} must be an iterable of strings"
        ) from exc
    if not all(isinstance(item, str) for item in values):
        raise ValueError(f"QueryContract {field_name} elements must be strings")
    return values


def _normalize_json_value(value: Any, *, path: str) -> Any:
    if isinstance(value, (_FrozenMapping, _FrozenSequence)):
        return value
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        raise ValueError(f"QueryContract {path} must contain finite JSON numbers")
    if isinstance(value, Mapping):
        normalized = []
        if not all(isinstance(key, str) for key in value):
            raise ValueError(f"QueryContract {path} mapping keys must be strings")
        for key in sorted(value):
            normalized.append(
                (
                    key,
                    _normalize_json_value(value[key], path=f"{path}.{key}"),
                )
            )
        return _FrozenMapping(tuple(normalized))
    if isinstance(value, (list, tuple)):
        return _FrozenSequence(
            tuple(
                _normalize_json_value(item, path=f"{path}[{index}]")
                for index, item in enumerate(value)
            )
        )
    raise ValueError(f"QueryContract {path} contains a non-JSON-safe value")


def _restore_json_value(value: Any) -> Any:
    if isinstance(value, _FrozenMapping):
        return {key: _restore_json_value(item) for key, item in value}
    if isinstance(value, _FrozenSequence):
        return [_restore_json_value(item) for item in value]
    if isinstance(value, Mapping):
        return {key: _restore_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_restore_json_value(item) for item in value]
    return value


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
    "口碑",
    "体验",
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
    r"新品反馈$",
    r"(?:的)?(?:大众|用户|消费者|公众|网民)?(?:反馈|反映|评价|口碑|体验)(?:情况)?$",
    r"舆情情况$",
    r"影响情况$",
    r"情况$",
    r"内容$",
    r"影响$",
    r"舆情$",
    r"分析$",
)

_IPHONE_NUMERIC_MODEL_RE = re.compile(
    r"^iphone[\s-]*(?P<model>[1-9]\d?)$",
    re.IGNORECASE,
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


def _extract_explicit_boundary(text: str) -> Optional[Tuple[str, Tuple[str, ...]]]:
    match = re.search(
        r"主题\s*仅限\s*(?:“(?P<cn>[^”]+)”|\"(?P<double>[^\"]+)\"|"
        r"'(?P<single>[^']+)'|(?P<plain>.+?)(?="
        r"\s*(?:只分析|重点(?:关注)?|覆盖(?:项)?(?:为|包括)?|时间范围|报告要求)"
        r"|[，,。；;\r\n]|$))",
        text,
    )
    if not match:
        return None

    topic = next(value for value in match.groupdict().values() if value is not None)
    topic = re.sub(r"(?:品牌)?整体$", "", _compact_spaces(topic))
    if not topic:
        raise QueryContractAmbiguousError()

    coverage = re.search(
        r"覆盖(?:项)?(?:为|包括)?\s*(.+?)(?=\s*[，,]?\s*"
        r"(?:只分析|重点|时间范围|报告要求)|[。；;\r\n]|$)",
        text[match.end() :],
    )
    aliases = ()
    if coverage:
        parts = []
        for comma_part in re.split(r"[、,，]", coverage.group(1)):
            for conjunction_part in re.split(r"\s+[和与及]\s+", comma_part):
                parts.extend(_split_unspaced_coverage_part(conjunction_part))
        aliases = _dedupe(
            re.sub(r"等(?:品牌|型号|产品)?$", "", part.strip(" \t：:'\"“”"))
            for part in parts
        )
    return topic, aliases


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
    candidate_key = re.sub(r"\s+", "", text).casefold()
    for rule in _KNOWN_ENTITY_RULES:
        entity_values = (rule["topic"], *rule["triggers"])
        entity_keys = {
            re.sub(r"\s+", "", str(value)).casefold()
            for value in entity_values
        }
        if candidate_key in entity_keys:
            return (
                str(rule["topic"]),
                tuple(rule["aliases"]),
                tuple(rule["default_facets"]),
            )
    return None


def _extract_core_topic(text: str) -> str:
    quoted = _extract_quoted_phrases(text)
    candidate = quoted[0] if quoted else _fallback_topic(text)
    candidate = re.sub(
        r"^(?:请)?分析(?!仪|软)|^搜索(?!引擎|框)|^关于|^研究(?!院|生)",
        "",
        candidate,
    )
    candidate = re.sub(
        r"^(?:analyze|research|search|about)(?:\s+|[：:]\s*)",
        "",
        candidate,
        flags=re.IGNORECASE,
    )
    boundary_terms = (
        *_FACET_TERMS,
        "舆情",
        "影响",
        "情况",
        "内容",
        "讨论",
        "新闻",
        "动态",
        "new products",
        "feedback",
        "reviews",
        "price",
    )
    candidate = _strip_topic_suffixes(candidate)
    boundary_positions = _topic_boundary_positions(candidate, boundary_terms)
    if boundary_positions:
        candidate = candidate[:min(boundary_positions)].rstrip("的")
    candidate = candidate.rstrip("的")
    if 2 <= len(candidate) <= 30:
        return candidate
    raise QueryContractAmbiguousError()


def _extract_iphone_model_aliases(topic: str) -> Tuple[str, ...]:
    match = _IPHONE_NUMERIC_MODEL_RE.fullmatch(_compact_spaces(topic))
    if not match:
        return ()
    model = match.group("model")
    return (
        f"iPhone {model}",
        f"iPhone-{model}",
        f"苹果iPhone{model}",
        f"苹果 iPhone {model}",
    )


def _extract_topic_aliases(topic: str) -> Tuple[str, ...]:
    """Keep deterministic aliases for explicit models and multi-entity topics."""
    model_aliases = _extract_iphone_model_aliases(topic)
    if model_aliases:
        return model_aliases

    direct_parts = re.split(r"[、,，]|\s+[和与及]\s+", topic)
    if len(direct_parts) > 1:
        return _dedupe(
            cleaned
            for part in direct_parts
            if len(cleaned := _compact_spaces(part).rstrip("的")) >= 2
        )

    for match in re.finditer(r"[和与及]", topic):
        left = _compact_spaces(topic[: match.start()]).rstrip("的")
        right = _compact_spaces(topic[match.end() :]).rstrip("的")
        if _has_shared_entity_suffix(left, right):
            return _dedupe((left, right))
    return ()


def _split_unspaced_coverage_part(value: str) -> Tuple[str, ...]:
    cleaned = _compact_spaces(value)
    if not cleaned:
        return ()
    parts = tuple(_compact_spaces(part) for part in re.split(r"[和与及]", cleaned))
    if len(parts) > 1 and all(len(part) >= 2 for part in parts):
        return parts
    return (cleaned,)


def _topic_boundary_positions(
    candidate: str, boundary_terms: Iterable[str]
) -> Tuple[int, ...]:
    positions = []
    terms = tuple(boundary_terms)
    for term in terms:
        flags = re.IGNORECASE if term.isascii() else 0
        for match in re.finditer(re.escape(term), candidate, flags=flags):
            if match.start() <= 0:
                continue
            before = candidate[match.start() - 1]
            after = candidate[match.end() :]
            if term.isascii() and before.isalnum():
                continue
            if term.isascii() and after and after[0].isalnum():
                continue
            if not after and term in _FACET_TERMS:
                continue
            if (
                not after
                or after[0].isspace()
                or after[0] in "：:，,。.；;、"
                or any(after.startswith(other) for other in terms)
            ):
                positions.append(match.start())
    return tuple(positions)


def _has_shared_entity_suffix(left: str, right: str) -> bool:
    if len(left) < 2 or len(right) < 2:
        return False
    max_length = min(len(left), len(right), 6)
    return any(left.endswith(right[-length:]) for length in range(2, max_length + 1))


def _fallback_topic(text: str) -> str:
    lines = [_compact_spaces(line) for line in str(text or "").splitlines()]
    candidate = next((line for line in lines if line), "")
    candidate = _strip_topic_suffixes(candidate)
    instruction_terms = (
        "流程",
        "平台数据",
        "时间范围",
        "交付要求",
        "报告要求",
        "生成详细报告",
        "调用",
        "数据库",
        "search_history",
        "没有明确写出主题",
        "未提供研究对象",
        "可以是",
        "例如",
        "比如",
        "一个对象",
        "某个对象",
        "一个主题",
        "generate report",
    )
    candidate_key = candidate.casefold()
    if not candidate or any(
        term.casefold() in candidate_key for term in instruction_terms
    ):
        raise QueryContractAmbiguousError()
    return candidate
