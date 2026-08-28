"""Report-scoped evidence identity, deduplication, and stable citations."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import asdict, dataclass, replace
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..utils.evidence_guard import EvidencePack, EvidenceSource
from ..utils.research_errors import CatalogIntegrityError


EVIDENCE_CATALOG_SCHEMA_VERSION = 3
_READABLE_CATALOG_SCHEMA_VERSIONS = frozenset({2, 3})
EVIDENCE_KEY_VERSION = "evidence-key-v1"
_CATALOG_KEYS = frozenset({"schema_version", "key_version", "entries"})
_ENTRY_KEYS = frozenset(
    {
        "evidence_key",
        "citation_id",
        "evidence_ids",
        "platform",
        "source_table",
        "content_type",
        "source_id",
        "url",
        "title",
        "content",
        "author",
        "published_date",
        "matched_facets",
    }
)
_LEGACY_ENTRY_KEYS = _ENTRY_KEYS.difference({"matched_facets"})
_CITATION_RE = re.compile(r"^S([1-9]\d*)$")
_ZERO_WIDTH_RE = re.compile("[\u200b-\u200d\ufeff]")
_SPACE_RE = re.compile(r"\s+")
_TRACKING_QUERY_KEYS = frozenset({"spm"})
_PLATFORM_ALIASES = {
    "weibo": "wb",
    "微博": "wb",
    "douyin": "dy",
    "抖音": "dy",
    "bilibili": "bili",
    "哔哩哔哩": "bili",
    "xiaohongshu": "xhs",
    "小红书": "xhs",
}


class EvidenceCatalogError(CatalogIntegrityError):
    """A stable, fail-closed evidence identity error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, failure_stage="evidence_catalog")
        self.code = code


@dataclass(frozen=True)
class EvidenceCatalogEntry:
    evidence_key: str
    citation_id: str
    evidence_ids: Tuple[str, ...]
    platform: str
    source_table: str
    content_type: str
    source_id: str
    url: str
    title: str
    content: str
    author: str
    published_date: Optional[str]
    matched_facets: Tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "EvidenceCatalogEntry":
        if not isinstance(payload, Mapping) or set(payload) not in {
            _ENTRY_KEYS,
            _LEGACY_ENTRY_KEYS,
        }:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据目录条目字段不符合 schema"
            )
        evidence_ids = payload.get("evidence_ids")
        if not isinstance(evidence_ids, list) or not all(
            isinstance(item, str) and item for item in evidence_ids
        ):
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据目录永久 ID 列表无效"
            )
        values = dict(payload)
        values["evidence_ids"] = tuple(evidence_ids)
        matched_facets = values.get("matched_facets", [])
        if not isinstance(matched_facets, list) or not all(
            isinstance(item, str) and item for item in matched_facets
        ):
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据目录语义标签无效"
            )
        values["matched_facets"] = tuple(dict.fromkeys(matched_facets))
        try:
            return cls(**values)
        except TypeError as exc:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据目录条目类型无效"
            ) from exc

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["evidence_ids"] = list(self.evidence_ids)
        payload["matched_facets"] = list(self.matched_facets)
        return payload


@dataclass(frozen=True)
class EvidenceRegistration:
    evidence_key: str
    citation_id: str
    reused: bool


class EvidenceCatalog:
    """Sequential, report-scoped evidence registry."""

    def __init__(self, entries: Iterable[EvidenceCatalogEntry] = ()) -> None:
        self._entries = list(entries)
        self._rebuild_indexes(validate=True)

    @property
    def schema_version(self) -> int:
        return EVIDENCE_CATALOG_SCHEMA_VERSION

    @property
    def entries(self) -> Tuple[EvidenceCatalogEntry, ...]:
        return tuple(self._entries)

    @property
    def evidence_ids(self) -> Tuple[str, ...]:
        return tuple(
            evidence_id
            for entry in self._entries
            for evidence_id in entry.evidence_ids
        )

    def register(self, raw_evidence: Mapping[str, Any]) -> EvidenceRegistration:
        normalized = _normalize_raw_evidence(raw_evidence)
        evidence_key = build_evidence_key(normalized)
        evidence_ids = _evidence_ids(raw_evidence)
        self._validate_permanent_ids(evidence_ids, evidence_key)

        existing_index = self._by_key.get(evidence_key)
        if existing_index is None:
            entry = EvidenceCatalogEntry(
                evidence_key=evidence_key,
                citation_id=f"S{len(self._entries) + 1}",
                evidence_ids=evidence_ids,
                **normalized,
            )
            self._entries.append(entry)
            self._rebuild_indexes(validate=True)
            return EvidenceRegistration(evidence_key, entry.citation_id, False)

        existing = self._entries[existing_index]
        enriched = _merge_compatible(existing, normalized, evidence_ids)
        if enriched != existing:
            self._entries[existing_index] = enriched
            self._rebuild_indexes(validate=True)
        return EvidenceRegistration(evidence_key, existing.citation_id, True)

    def resolve(
        self, evidence_refs: Iterable[str], max_sources: Optional[int] = None
    ) -> EvidencePack:
        refs = _dedupe_strings(evidence_refs)
        if max_sources is not None:
            if type(max_sources) is not int or max_sources < 0:
                raise ValueError("max_sources must be a non-negative integer")
            refs = refs[:max_sources]
        sources = []
        for evidence_key in refs:
            index = self._by_key.get(evidence_key)
            if index is None:
                raise EvidenceCatalogError(
                    "EVIDENCE_REFERENCE_UNKNOWN", "段落引用了不存在的 evidence_key"
                )
            entry = self._entries[index]
            sources.append(
                EvidenceSource(
                    entry.citation_id,
                    title=entry.title,
                    content=entry.content,
                    url=entry.url,
                )
            )
        return EvidencePack(tuple(sources))

    def referenced_sources(self, citation_ids: Iterable[str]) -> EvidencePack:
        refs = []
        for citation_id in _dedupe_strings(citation_ids):
            index = self._by_citation.get(citation_id)
            if index is None:
                raise EvidenceCatalogError(
                    "EVIDENCE_REFERENCE_UNKNOWN", "正文引用了不存在的 citation_id"
                )
            refs.append(self._entries[index].evidence_key)
        return self.resolve(refs)

    def to_evidence_pack(
        self, evidence_refs: Optional[Iterable[str]] = None
    ) -> EvidencePack:
        refs = (
            (entry.evidence_key for entry in self._entries)
            if evidence_refs is None
            else evidence_refs
        )
        return self.resolve(refs)

    def entry_for_citation(self, citation_id: str) -> EvidenceCatalogEntry:
        index = self._by_citation.get(citation_id)
        if index is None:
            raise EvidenceCatalogError(
                "EVIDENCE_REFERENCE_UNKNOWN", "citation_id 不存在"
            )
        return self._entries[index]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": EVIDENCE_CATALOG_SCHEMA_VERSION,
            "key_version": EVIDENCE_KEY_VERSION,
            "entries": [entry.to_dict() for entry in self._entries],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "EvidenceCatalog":
        if not isinstance(payload, Mapping) or set(payload) != _CATALOG_KEYS:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据目录字段不符合 schema"
            )
        if payload.get("schema_version") not in _READABLE_CATALOG_SCHEMA_VERSIONS:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据目录 schema 版本无效"
            )
        if payload.get("key_version") != EVIDENCE_KEY_VERSION:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据键版本无效"
            )
        entries = payload.get("entries")
        if not isinstance(entries, list):
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据目录 entries 必须是列表"
            )
        return cls(EvidenceCatalogEntry.from_dict(item) for item in entries)

    def _validate_permanent_ids(
        self, evidence_ids: Iterable[str], evidence_key: str
    ) -> None:
        for evidence_id in evidence_ids:
            known_key = self._by_evidence_id.get(evidence_id)
            if known_key is not None and known_key != evidence_key:
                raise EvidenceCatalogError(
                    "EVIDENCE_IDENTITY_CONFLICT",
                    "同一永久 evidence_id 指向不同证据身份",
                )

    def _rebuild_indexes(self, validate: bool) -> None:
        self._by_key: Dict[str, int] = {}
        self._by_citation: Dict[str, int] = {}
        self._by_evidence_id: Dict[str, str] = {}
        source_identities: Dict[Tuple[str, str, str, str], str] = {}
        for index, entry in enumerate(self._entries):
            expected_citation = f"S{index + 1}"
            if (
                not isinstance(entry, EvidenceCatalogEntry)
                or entry.citation_id != expected_citation
                or _CITATION_RE.fullmatch(entry.citation_id) is None
                or entry.evidence_key in self._by_key
                or entry.citation_id in self._by_citation
            ):
                raise EvidenceCatalogError(
                    "EVIDENCE_CATALOG_CORRUPT", "证据目录编号或索引损坏"
                )
            expected_key = build_evidence_key(_entry_identity_payload(entry))
            if validate and entry.evidence_key != expected_key:
                raise EvidenceCatalogError(
                    "EVIDENCE_CATALOG_CORRUPT", "证据目录 evidence_key 校验失败"
                )
            self._by_key[entry.evidence_key] = index
            self._by_citation[entry.citation_id] = index
            if entry.source_id:
                identity = (
                    entry.platform,
                    entry.source_table,
                    entry.content_type,
                    entry.source_id,
                )
                previous = source_identities.get(identity)
                if previous is not None and previous != entry.evidence_key:
                    raise EvidenceCatalogError(
                        "EVIDENCE_CATALOG_CORRUPT", "原始 source identity 重复"
                    )
                source_identities[identity] = entry.evidence_key
            for evidence_id in entry.evidence_ids:
                previous = self._by_evidence_id.get(evidence_id)
                if previous is not None and previous != entry.evidence_key:
                    raise EvidenceCatalogError(
                        "EVIDENCE_CATALOG_CORRUPT", "永久 evidence_id 映射冲突"
                    )
                self._by_evidence_id[evidence_id] = entry.evidence_key


def build_evidence_key(raw_evidence: Mapping[str, Any]) -> str:
    normalized = _normalize_raw_evidence(raw_evidence)
    if normalized["source_id"]:
        fields = (
            normalized["platform"],
            normalized["source_table"],
            normalized["content_type"],
            normalized["source_id"],
        )
    else:
        if not (
            normalized["url"] or normalized["title"] or normalized["content"]
        ):
            raise EvidenceCatalogError(
                "INVALID_EVIDENCE_IDENTITY", "证据没有可靠原始身份或内容指纹"
            )
        fields = (
            normalized["platform"],
            normalized["source_table"],
            normalized["content_type"],
            normalized["url"],
            normalized["title"],
            normalized["content"],
            normalized["author"],
            normalized["published_date"] or "",
        )
    canonical = (EVIDENCE_KEY_VERSION + "\0" + "\0".join(fields)).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _normalize_raw_evidence(raw: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise EvidenceCatalogError(
            "INVALID_EVIDENCE_IDENTITY", "证据必须是字段映射"
        )
    platform = _controlled_name(raw.get("platform"), aliases=_PLATFORM_ALIASES)
    source_table = _controlled_name(raw.get("source_table"))
    content_type = _controlled_name(raw.get("content_type"))
    if not platform or not source_table or not content_type:
        raise EvidenceCatalogError(
            "INVALID_EVIDENCE_IDENTITY", "证据缺少平台、来源表或内容类型"
        )
    published = _normalize_text(raw.get("published_date"))
    return {
        "platform": platform,
        "source_table": source_table,
        "content_type": content_type,
        "source_id": _normalize_text(raw.get("source_id")),
        "url": _canonical_url(raw.get("url") or raw.get("source_url")),
        "title": _normalize_text(raw.get("title")),
        "content": _normalize_text(raw.get("content") or raw.get("raw_content")),
        "author": _normalize_text(raw.get("author")),
        "published_date": published or None,
        "matched_facets": _normalized_facets(raw.get("matched_facets", ())),
    }


def _entry_identity_payload(entry: EvidenceCatalogEntry) -> Dict[str, Any]:
    return {
        "platform": entry.platform,
        "source_table": entry.source_table,
        "content_type": entry.content_type,
        "source_id": entry.source_id,
        "url": entry.url,
        "title": entry.title,
        "content": entry.content,
        "author": entry.author,
        "published_date": entry.published_date,
        "matched_facets": entry.matched_facets,
    }


def _merge_compatible(
    existing: EvidenceCatalogEntry,
    incoming: Mapping[str, Any],
    evidence_ids: Tuple[str, ...],
) -> EvidenceCatalogEntry:
    values = {}
    for field in (
        "platform",
        "source_table",
        "content_type",
        "source_id",
        "url",
        "title",
        "content",
        "author",
        "published_date",
    ):
        old = getattr(existing, field)
        new = incoming.get(field)
        if old and new and old != new:
            raise EvidenceCatalogError(
                "EVIDENCE_IDENTITY_CONFLICT",
                f"同一证据身份的 {field} 字段发生冲突",
            )
        values[field] = old or new
    values["matched_facets"] = _dedupe_strings(
        (*existing.matched_facets, *tuple(incoming.get("matched_facets", ()) or ()))
    )
    merged_ids = _dedupe_strings((*existing.evidence_ids, *evidence_ids))
    return replace(existing, evidence_ids=merged_ids, **values)


def _evidence_ids(raw: Mapping[str, Any]) -> Tuple[str, ...]:
    values = []
    one = raw.get("evidence_id") if isinstance(raw, Mapping) else None
    if one:
        values.append(one)
    many = raw.get("evidence_ids") if isinstance(raw, Mapping) else None
    if many:
        if isinstance(many, str) or not isinstance(many, Iterable):
            raise EvidenceCatalogError(
                "INVALID_EVIDENCE_IDENTITY", "evidence_ids 必须是字符串列表"
            )
        values.extend(many)
    normalized = tuple(_normalize_text(value) for value in values)
    if any(not value for value in normalized):
        raise EvidenceCatalogError(
            "INVALID_EVIDENCE_IDENTITY", "永久 evidence_id 不能为空"
        )
    return _dedupe_strings(normalized)


def _normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", "" if value is None else str(value))
    text = _ZERO_WIDTH_RE.sub("", text)
    return _SPACE_RE.sub(" ", text).strip()


def _normalized_facets(value: Any) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Iterable):
        raise EvidenceCatalogError(
            "INVALID_EVIDENCE_IDENTITY", "matched_facets 必须是字符串列表"
        )
    normalized = tuple(_normalize_text(item) for item in value)
    if any(not item for item in normalized):
        raise EvidenceCatalogError(
            "INVALID_EVIDENCE_IDENTITY", "matched_facets 不能为空"
        )
    return tuple(dict.fromkeys(normalized))


def _controlled_name(value: Any, aliases: Optional[Mapping[str, str]] = None) -> str:
    normalized = _normalize_text(value).lower()
    return (aliases or {}).get(normalized, normalized)


def _canonical_url(value: Any) -> str:
    raw = _normalize_text(value)
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        if not scheme or not host:
            return raw
        port = parsed.port
        default_port = (scheme == "http" and port == 80) or (
            scheme == "https" and port == 443
        )
        netloc = host if port is None or default_port else f"{host}:{port}"
        path = parsed.path or "/"
        query_items = []
        for key, item in parse_qsl(parsed.query, keep_blank_values=True):
            lowered = key.lower()
            if lowered.startswith("utm_") or lowered in _TRACKING_QUERY_KEYS:
                continue
            query_items.append((key, item))
        query = urlencode(sorted(query_items), doseq=True)
        return urlunsplit((scheme, netloc, path, query, ""))
    except (TypeError, ValueError):
        return raw


def _dedupe_strings(values: Iterable[str]) -> Tuple[str, ...]:
    result = []
    seen = set()
    for value in values or ():
        if not isinstance(value, str) or not value:
            raise EvidenceCatalogError(
                "EVIDENCE_CATALOG_CORRUPT", "证据引用必须是非空字符串"
            )
        if value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)

