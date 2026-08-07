"""Deterministic topic relevance filtering for Insight search evidence."""

import re
from dataclasses import dataclass
from typing import Any, Iterable, List, Sequence


@dataclass(frozen=True)
class TopicTerms:
    """Topic anchors derived from the immutable user query/contract."""

    original_query: str
    strong_terms: Sequence[str]
    all_terms: Sequence[str]


_GENERIC_STOPWORDS = {
    "关于", "有关", "最新", "舆情", "话题", "分析", "数据库", "报告", "研究", "中的", "中", "的", "和",
    "相关", "内容", "趋势", "讨论", "深度", "重新", "保存", "生成", "一下", "看看",
}

_APPLE_PHONE_STRONG_TERMS = (
    "苹果手机",
    "iphone",
    "i phone",
    "i-phone",
    "iphone17",
    "iphone 17",
    "iphone18",
    "iphone 18",
    "17pm",
    "18pm",
    "苹果 手机",
    "苹果智能手机",
)

_AI_STRONG_TERMS = (
    "人工智能",
    "生成式ai",
    "生成式 ai",
    "大模型",
    "语言模型",
    "机器学习",
    "深度学习",
    "aigc",
    "llm",
    "chatgpt",
)

_NEGATIVE_OFF_TOPIC_TERMS = (
    "卫生巾",
    "淘淘氧棉",
    "行李箱",
    "登机箱",
    "旅行箱",
    "空调开关",
    "遥控器没反应",
    "冰箱",
    "月经",
    "虫卵",
)

_IPHONE_DIRECT_RE = re.compile(
    r"(?<![a-z0-9])i[\s-]*phone(?:\s*(?:[0-9]{1,2}|1[0-9])\s*(?:pro\s*max|pro|max|plus|mini|pm)?)?(?![a-z])",
    re.IGNORECASE,
)
_IPHONE_COMPACT_MODEL_RE = re.compile(
    r"(?<![a-z0-9])iphone(?:[0-9]{1,2}|1[0-9])(?:promax|pro|max|plus|mini|pm)?(?![a-z0-9])",
    re.IGNORECASE,
)
_IPHONE_SHORT_MODEL_RE = re.compile(r"(?<![a-z0-9])(?:17|18)\s*pm(?![a-z0-9])", re.IGNORECASE)
_IPHONE_GIBBERISH_RE = re.compile(r"(?<![a-z0-9])iphone[a-z]{8,}(?![a-z0-9])", re.IGNORECASE)
_IPHONE_ENGLISH_ANALOGY_RE = re.compile(
    r"\b(?:like\s+iphone|as\s+(?:ubiquitous\s+)?as\s+iphone|iphone\s+as\s+a\s+metaphor)\b",
    re.IGNORECASE,
)
_IPHONE_NORMALIZED_ANALOGY_PATTERNS = (
    "像iphone一样",
    "像iphone一樣",
    "iphone一样普及",
    "iphone一樣普及",
    "如同iphone",
)


def _normalize(text: Any) -> str:
    value = "" if text is None else str(text)
    value = value.lower()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", value)


def _as_text(result: Any) -> str:
    if isinstance(result, dict):
        pieces = [
            result.get("title"),
            result.get("content"),
            result.get("raw_content"),
            result.get("url"),
            result.get("source_keyword"),
        ]
    else:
        pieces = [
            getattr(result, "title_or_content", None),
            getattr(result, "title", None),
            getattr(result, "content", None),
            getattr(result, "raw_content", None),
            getattr(result, "url", None),
            getattr(result, "source_keyword", None),
        ]
    return " ".join(str(piece) for piece in pieces if piece)


def _extract_query_text(query_contract_or_query: Any) -> str:
    if isinstance(query_contract_or_query, str):
        return query_contract_or_query
    if isinstance(query_contract_or_query, dict):
        parts = [
            query_contract_or_query.get("topic"),
            query_contract_or_query.get("query"),
            query_contract_or_query.get("original_query"),
        ]
        aliases = query_contract_or_query.get("topic_aliases") or query_contract_or_query.get("aliases") or []
        if isinstance(aliases, (list, tuple, set)):
            parts.extend(aliases)
        else:
            parts.append(aliases)
        return " ".join(str(part) for part in parts if part)

    parts = [
        getattr(query_contract_or_query, "topic", None),
        getattr(query_contract_or_query, "query", None),
        getattr(query_contract_or_query, "original_query", None),
    ]
    aliases = getattr(query_contract_or_query, "topic_aliases", None) or getattr(query_contract_or_query, "aliases", None) or []
    if isinstance(aliases, (list, tuple, set)):
        parts.extend(aliases)
    else:
        parts.append(aliases)
    return " ".join(str(part) for part in parts if part)


def _generic_terms(query_text: str) -> List[str]:
    terms: List[str] = []
    for token in re.split(r"[\s,???;?:?/\\|]+", query_text):
        token = token.strip()
        if not token or token in _GENERIC_STOPWORDS:
            continue
        normalized = _normalize(token)
        if len(normalized) >= 2 and normalized not in _GENERIC_STOPWORDS:
            terms.append(token)
    compact = _normalize(query_text)
    for stopword in _GENERIC_STOPWORDS:
        compact = compact.replace(_normalize(stopword), "")
    if len(compact) >= 2:
        terms.append(compact)
    return terms


def build_topic_terms(query_contract_or_query: Any) -> TopicTerms:
    """Build deterministic topic anchors from the original user topic/contract."""

    query_text = _extract_query_text(query_contract_or_query).strip()
    query_norm = _normalize(query_text)
    strong_terms: List[str] = []

    if "苹果手机" in query_norm or "iphone" in query_norm:
        strong_terms.extend(_APPLE_PHONE_STRONG_TERMS)
    elif "人工智能" in query_norm or "aigc" in query_norm or re.search(r"\bai\b", query_text, re.I):
        strong_terms.extend(_AI_STRONG_TERMS)
        strong_terms.append("ai")
    else:
        strong_terms.extend(_generic_terms(query_text))

    deduped: List[str] = []
    seen = set()
    for term in strong_terms:
        normalized = _normalize(term)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        deduped.append(term)

    return TopicTerms(original_query=query_text, strong_terms=tuple(deduped), all_terms=tuple(deduped))


def _has_any_term(text: str, terms: Iterable[str]) -> bool:
    normalized_text = _normalize(text)
    for term in terms:
        normalized_term = _normalize(term)
        if normalized_term and normalized_term in normalized_text:
            return True
    return False


def _is_apple_phone_terms(terms: TopicTerms) -> bool:
    normalized_terms = {_normalize(term) for term in terms.strong_terms}
    return bool(normalized_terms & {"苹果手机", "苹果智能手机", "iphone", "iphone17", "iphone18"})


def _is_apple_phone_relevant_text(text: str, terms: TopicTerms) -> bool:
    lowered = text.lower()
    normalized_text = _normalize(text)

    if _IPHONE_GIBBERISH_RE.search(lowered):
        return False
    if _IPHONE_ENGLISH_ANALOGY_RE.search(lowered):
        return False
    if any(pattern in normalized_text for pattern in _IPHONE_NORMALIZED_ANALOGY_PATTERNS):
        return False

    non_iphone_terms = [
        term
        for term in terms.strong_terms
        if not _normalize(term).startswith("iphone")
        and _normalize(term) not in {"iphone", "17pm", "18pm"}
    ]
    if _has_any_term(text, non_iphone_terms):
        return True
    if _IPHONE_COMPACT_MODEL_RE.search(text):
        return True
    if _IPHONE_DIRECT_RE.search(text):
        return True
    if _IPHONE_SHORT_MODEL_RE.search(text):
        return True
    return False


def is_topic_relevant_result(result: Any, query_contract_or_query: Any, generated_query: str = "") -> bool:
    """Return True only when a search result itself matches the original topic.

    generated_query is deliberately not used for matching because generated search
    queries are a known source of topic drift.
    """

    terms = build_topic_terms(query_contract_or_query)
    if not terms.strong_terms:
        return True

    text = _as_text(result)
    if not text.strip():
        return False

    if _has_any_term(text, _NEGATIVE_OFF_TOPIC_TERMS):
        return False
    if _is_apple_phone_terms(terms):
        return _is_apple_phone_relevant_text(text, terms)
    if _has_any_term(text, terms.strong_terms):
        return True
    return False


def filter_topic_relevant_results(results: Iterable[Any], query_contract_or_query: Any, generated_query: str = "") -> List[Any]:
    """Filter QueryResult-like objects/dicts before they enter search_history."""

    return [
        result for result in list(results or [])
        if is_topic_relevant_result(result, query_contract_or_query, generated_query=generated_query)
    ]


def filter_topic_relevant_sources(sources: Iterable[Any], query_contract_or_query: Any) -> List[Any]:
    """Filter evidence source dictionaries before building an evidence pack."""

    return filter_topic_relevant_results(sources, query_contract_or_query)
