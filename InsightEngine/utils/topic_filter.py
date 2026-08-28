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


@dataclass(frozen=True)
class TopicFilterOutcome:
    """Filtered results plus count-only rejection diagnostics."""

    results: Sequence[Any]
    body_topic_matches: int
    keyword_only_hit_dropped: int
    provenance_mismatch_dropped: int
    off_topic_dropped: int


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


def _body_text(result: Any) -> str:
    if isinstance(result, dict):
        pieces = [
            result.get("title"),
            result.get("content"),
            result.get("raw_content"),
            result.get("url"),
        ]
    else:
        pieces = [
            getattr(result, "title_or_content", None),
            getattr(result, "title", None),
            getattr(result, "content", None),
            getattr(result, "raw_content", None),
            getattr(result, "url", None),
        ]
    return " ".join(str(piece) for piece in pieces if piece)


def _provenance_keyword(result: Any) -> str:
    if isinstance(result, dict):
        value = result.get("source_keyword")
    else:
        value = getattr(result, "source_keyword", None)
    return str(value or "").strip()


def _verified_parent_result(result: Any) -> bool:
    if isinstance(result, dict):
        def value(name: str, default: Any = None) -> Any:
            return result.get(name, default)
    else:
        def value(name: str, default: Any = None) -> Any:
            return getattr(result, name, default)
    return (
        str(value("content_type", "") or "").strip().casefold() == "comment"
        and value("parent_subject_verified", False) is True
        and bool(str(value("source_id", "") or "").strip())
        and bool(str(value("parent_source_id", "") or "").strip())
        and bool(str(value("parent_source_table", "") or "").strip())
    )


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


def _structured_subject_terms(query_contract_or_query: Any) -> Sequence[str]:
    if isinstance(query_contract_or_query, dict):
        topic = query_contract_or_query.get("topic")
        aliases = query_contract_or_query.get("topic_aliases") or ()
    elif not isinstance(query_contract_or_query, str):
        topic = getattr(query_contract_or_query, "topic", None)
        aliases = getattr(query_contract_or_query, "topic_aliases", ()) or ()
    else:
        return ()

    values = []
    seen = set()
    for value in (topic, *aliases):
        cleaned = str(value or "").strip()
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            values.append(cleaned)
    return tuple(values)


def _iphone_model_number(term: str) -> str:
    normalized = _normalize(term)
    if normalized.startswith("苹果"):
        normalized = normalized[len("苹果") :]
    match = re.fullmatch(r"iphone(?P<model>[1-9]\d?)", normalized)
    return match.group("model") if match else ""


def _matches_subject_term(text: str, term: str) -> bool:
    model = _iphone_model_number(term)
    if model:
        pattern = re.compile(
            rf"(?<![a-z0-9])(?:苹果\s*)?i[\s-]*phone[\s-]*{model}"
            rf"(?![0-9a-z])"
            rf"(?![\s-]*(?:pro(?:\s*max)?|max|plus|mini|pm)\b)",
            re.IGNORECASE,
        )
        return bool(pattern.search(text))
    normalized_term = _normalize(term)
    return bool(normalized_term and normalized_term in _normalize(text))


def _body_matches(text: str, query_contract_or_query: Any) -> bool:
    structured_terms = _structured_subject_terms(query_contract_or_query)
    if structured_terms:
        normalized_terms = {_normalize(term) for term in structured_terms}
        if normalized_terms.intersection({"苹果手机", "苹果智能手机", "iphone"}):
            terms = build_topic_terms(query_contract_or_query)
            return _is_apple_phone_relevant_text(text, terms)
        return any(
            _matches_subject_term(text, term) for term in structured_terms
        )

    terms = build_topic_terms(query_contract_or_query)
    if _is_apple_phone_terms(terms):
        return _is_apple_phone_relevant_text(text, terms)
    return not terms.strong_terms or _has_any_term(text, terms.strong_terms)


def body_matches_subject(text: str, query_contract_or_query: Any) -> bool:
    """Match factual body text against the topic and its strict aliases."""
    if not str(text or "").strip():
        return False
    return _body_matches(str(text), query_contract_or_query)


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

    text = _body_text(result)
    if not text.strip():
        return False

    if _verified_parent_result(result):
        return True
    if _has_any_term(text, _NEGATIVE_OFF_TOPIC_TERMS):
        return False
    return body_matches_subject(text, query_contract_or_query)


def filter_topic_relevant_results_with_stats(
    results: Iterable[Any],
    query_contract_or_query: Any,
    generated_query: str = "",
    crawl_keywords: Sequence[str] = (),
) -> TopicFilterOutcome:
    """Filter results while keeping provenance separate from factual body text."""

    accepted = []
    body_matches = 0
    keyword_only = 0
    provenance_mismatch = 0
    off_topic = 0
    allowed_keywords = {
        str(keyword).strip().casefold()
        for keyword in crawl_keywords
        if str(keyword or "").strip()
    }

    for result in list(results or []):
        body = _body_text(result)
        body_match = (
            bool(body.strip())
            and not _has_any_term(body, _NEGATIVE_OFF_TOPIC_TERMS)
            and body_matches_subject(body, query_contract_or_query)
        )
        inherited_match = _verified_parent_result(result)
        provenance = _provenance_keyword(result)
        provenance_allowed = (
            not allowed_keywords or provenance.casefold() in allowed_keywords
        )
        if body_match or inherited_match:
            body_matches += int(body_match)
            if provenance_allowed:
                accepted.append(result)
            else:
                provenance_mismatch += 1
            continue
        if provenance and (
            provenance.casefold() in allowed_keywords
            or body_matches_subject(provenance, query_contract_or_query)
        ):
            keyword_only += 1
        else:
            off_topic += 1

    return TopicFilterOutcome(
        results=tuple(accepted),
        body_topic_matches=body_matches,
        keyword_only_hit_dropped=keyword_only,
        provenance_mismatch_dropped=provenance_mismatch,
        off_topic_dropped=off_topic,
    )


def filter_topic_relevant_results(results: Iterable[Any], query_contract_or_query: Any, generated_query: str = "") -> List[Any]:
    """Filter QueryResult-like objects/dicts before they enter search_history."""

    outcome = filter_topic_relevant_results_with_stats(
        results,
        query_contract_or_query,
        generated_query=generated_query,
    )
    return list(outcome.results)


def filter_topic_relevant_sources(sources: Iterable[Any], query_contract_or_query: Any) -> List[Any]:
    """Filter evidence source dictionaries before building an evidence pack."""

    return filter_topic_relevant_results(sources, query_contract_or_query)
