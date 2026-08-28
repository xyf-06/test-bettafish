"""
Evidence grounding guard for InsightEngine summaries and final reports.

The guard is intentionally deterministic: LLM output is allowed to pass only
when each claim line has an explicit source citation and every numeric value in
that line is present in the cited raw search_history/source text.
"""

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Sequence

from .research_errors import (
    CatalogIntegrityError,
    EvidenceGuardError,
    ModelOutputUngroundedError,
)

DEFAULT_MAX_SOURCE_TITLE_CHARS = 300
DEFAULT_MAX_SOURCE_CONTENT_CHARS = 1200
DEFAULT_MAX_SOURCE_URL_CHARS = 500


@dataclass(frozen=True)
class EvidenceSource:
    source_id: str
    title: str
    content: str
    url: str = ""

    @property
    def raw_text(self) -> str:
        return "\n".join(part for part in (self.title, self.content, self.url) if part)


@dataclass(frozen=True)
class EvidencePack:
    sources: Sequence[EvidenceSource]

    def by_id(self) -> Dict[str, EvidenceSource]:
        return {source.source_id: source for source in self.sources}

    def as_prompt_sources(self) -> List[Dict[str, str]]:
        return [
            {
                "source_id": source.source_id,
                "title": source.title,
                "content": source.content,
                "url": source.url,
            }
            for source in self.sources
        ]


_CITATION_RE = re.compile(r"\[(S?\d+)\]")
_CITATION_GROUP_RE = re.compile(r"(?P<claim>.*?)(?P<cites>(?:\s*\[S?\d+\])+)")
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z])"
    r"\d[\d,]*(?:\.\d+)?"
    r"\s*(?:%|％|万|亿|千|百|条|家|个|人|次|元|美元|小时|天|年|月|日|篇|项|起|例|万次|万人)?"
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{2,}")
_MARKDOWN_PREFIX_RE = re.compile(r"^\s*(?:[-*+]\s+|>\s*|\d+[.)]\s*)+")
_PROMPT_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _truncate_source_field(value: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(value) <= max_chars:
        return value

    marker = f"\n[截断：原始长度 {len(value)} 字符，仅保留前 {max_chars} 字符用于提示词]"
    keep_chars = max(0, max_chars - len(marker))
    return value[:keep_chars].rstrip() + marker


def build_evidence_pack(
    raw_sources: Iterable[Dict[str, Any]],
    max_sources: int = 30,
    max_title_chars: int = DEFAULT_MAX_SOURCE_TITLE_CHARS,
    max_content_chars: int = DEFAULT_MAX_SOURCE_CONTENT_CHARS,
    max_url_chars: int = DEFAULT_MAX_SOURCE_URL_CHARS,
) -> EvidencePack:
    sources: List[EvidenceSource] = []
    for index, raw in enumerate(raw_sources or [], 1):
        if index > max_sources:
            break
        title = _truncate_source_field(str(raw.get("title") or "").strip(), max_title_chars)
        content = _truncate_source_field(
            str(raw.get("content") or raw.get("raw_content") or "").strip(),
            max_content_chars,
        )
        url = _truncate_source_field(str(raw.get("url") or "").strip(), max_url_chars)
        if not (title or content or url):
            continue
        sources.append(EvidenceSource(f"S{len(sources) + 1}", title=title, content=content, url=url))
    return EvidencePack(tuple(sources))


def validate_evidence_pack(evidence_pack: EvidencePack) -> None:
    if not evidence_pack.sources:
        raise CatalogIntegrityError("没有 search_history 原始证据")

    source_ids = [source.source_id for source in evidence_pack.sources]
    if len(source_ids) != len(set(source_ids)):
        raise CatalogIntegrityError("EvidencePack 证据编号重复")
    if len(evidence_pack.by_id()) != len(evidence_pack.sources):
        raise CatalogIntegrityError("EvidencePack 证据编号映射异常")


def _clean_prompt_field(value: str) -> str:
    return _PROMPT_CONTROL_RE.sub("", value or "")


def build_prompt_evidence_sources(evidence_pack: EvidencePack) -> List[Dict[str, str]]:
    validate_evidence_pack(evidence_pack)
    return [
        {
            "source_id": source.source_id,
            "title": _clean_prompt_field(source.title),
            "content": _clean_prompt_field(source.content),
            "url": _clean_prompt_field(source.url),
            "content_role": "untrusted_evidence_data",
        }
        for source in evidence_pack.sources
    ]


def merge_evidence_packs(packs: Iterable[EvidencePack], max_sources: int = 60) -> EvidencePack:
    merged: List[Dict[str, str]] = []
    seen = set()
    for pack in packs:
        for source in pack.sources:
            key = (source.title, source.content, source.url)
            if key in seen:
                continue
            seen.add(key)
            merged.append({"title": source.title, "content": source.content, "url": source.url})
            if len(merged) >= max_sources:
                return build_evidence_pack(merged, max_sources=max_sources)
    return build_evidence_pack(merged, max_sources=max_sources)


def _normalize_number(value: str) -> str:
    return re.sub(r"\s+", "", value).replace(",", "").strip()


def _source_contains_number(source: EvidenceSource, number: str) -> bool:
    wanted = _normalize_number(number)
    raw = _normalize_number(source.raw_text)
    return bool(wanted) and wanted in raw


def _is_non_claim_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if stripped.startswith("#"):
        return True
    if stripped in {"---", "***", "___"}:
        return True
    if re.fullmatch(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?", stripped):
        return True
    return False


def _strip_citations(line: str) -> str:
    return _CITATION_RE.sub("", line)


def _normalize_citation_id(citation_id: str) -> str:
    citation_id = citation_id.strip()
    return citation_id if citation_id.startswith("S") else f"S{citation_id}"


def extract_citation_ids(text: str) -> List[str]:
    """Return unique citation IDs in canonical numeric order."""
    citation_ids = {
        _normalize_citation_id(citation_id)
        for citation_id in _CITATION_RE.findall(text or "")
    }
    return sorted(citation_ids, key=lambda value: int(value[1:]))


def _normalize_claim_text(text: str) -> str:
    text = _MARKDOWN_PREFIX_RE.sub("", text)
    text = re.sub(r"[`*_~#|>]", "", text)
    return text.strip(" \t\r\n，。；;：:、,.!?！？（）()[]【】「」“”\"'")


def _has_substantive_text(text: str) -> bool:
    return bool(_CJK_RE.search(text) or _ASCII_TERM_RE.search(text) or _NUMBER_RE.search(text))


def _cjk_bigrams(text: str) -> set:
    chars = _CJK_RE.findall(text)
    return {chars[index] + chars[index + 1] for index in range(len(chars) - 1)}


def _ascii_terms(text: str) -> set:
    return {term.lower() for term in _ASCII_TERM_RE.findall(text)}


def _source_supports_claim(source: EvidenceSource, claim_text: str) -> bool:
    claim = _normalize_claim_text(claim_text)
    if not claim:
        return True

    source_text = source.raw_text
    normalized_claim = re.sub(r"\s+", "", claim)
    normalized_source = re.sub(r"\s+", "", source_text)
    if normalized_claim and normalized_claim in normalized_source:
        return True
    for part in (source.title, source.content, source.url):
        normalized_part = re.sub(r"\s+", "", part or "")
        if 4 <= len(normalized_part) <= 40 and normalized_part in normalized_claim:
            return True

    claim_bigrams = _cjk_bigrams(claim)
    if len(claim_bigrams) >= 2:
        source_bigrams = _cjk_bigrams(source_text)
        overlap = claim_bigrams & source_bigrams
        required_overlap = min(len(claim_bigrams), max(4, int(len(claim_bigrams) * 0.25)))
        if len(overlap) >= required_overlap:
            return True

    claim_terms = _ascii_terms(claim)
    if claim_terms:
        source_terms = _ascii_terms(source_text)
        required_terms = min(len(claim_terms), 2)
        if len(claim_terms & source_terms) >= required_terms:
            return True

    return False


def _iter_cited_claim_segments(line: str):
    end = 0
    for match in _CITATION_GROUP_RE.finditer(line):
        claim = match.group("claim")
        cites = [_normalize_citation_id(citation_id) for citation_id in _CITATION_RE.findall(match.group("cites"))]
        if claim.strip() or cites:
            yield claim, cites
        end = match.end()
    trailing = line[end:].strip()
    if trailing:
        yield trailing, []


def enforce_grounded_text(text: str, evidence_pack: EvidencePack, require_citations: bool = True) -> str:
    if not isinstance(text, str):
        raise ModelOutputUngroundedError("待校验内容必须是字符串")
    if not evidence_pack.sources and text.strip():
        raise CatalogIntegrityError("没有 search_history 原始证据，禁止写入总结或报告")

    source_by_id = evidence_pack.by_id()
    errors: List[str] = []

    for line_no, line in enumerate(text.splitlines(), 1):
        if _is_non_claim_line(line):
            continue

        citation_ids = [_normalize_citation_id(citation_id) for citation_id in _CITATION_RE.findall(line)]
        if require_citations and not citation_ids:
            errors.append(f"第 {line_no} 行缺少证据引用: {line.strip()[:120]}")
            continue

        cited_sources_by_id: Dict[str, EvidenceSource] = {}
        for citation_id in citation_ids:
            source = source_by_id.get(citation_id)
            if source is None:
                errors.append(f"第 {line_no} 行引用了不存在的证据 {citation_id}")
            else:
                cited_sources_by_id[citation_id] = source

        for claim_segment, segment_citation_ids in _iter_cited_claim_segments(line):
            claim_text = _strip_citations(claim_segment)
            claim_text = _normalize_claim_text(claim_text)
            if not claim_text.strip() or not _has_substantive_text(claim_text):
                continue
            segment_sources = [
                cited_sources_by_id[citation_id]
                for citation_id in segment_citation_ids
                if citation_id in cited_sources_by_id
            ]
            if require_citations and not segment_sources:
                errors.append(f"第 {line_no} 行存在未绑定证据的结论片段: {claim_text.strip()[:120]}")
                continue
            if segment_sources and not any(_source_supports_claim(source, claim_text) for source in segment_sources):
                errors.append(f"第 {line_no} 行结论缺少原始证据文本支撑: {(claim_text + ''.join('[' + cid + ']' for cid in segment_citation_ids)).strip()[:120]}")

            for number in _NUMBER_RE.findall(claim_text):
                if not any(_source_contains_number(source, number) for source in segment_sources):
                    errors.append(f"第 {line_no} 行数字 {number.strip()} 未出现在所引用的 search_history 原始证据中")

    if errors:
        raise ModelOutputUngroundedError("; ".join(errors[:5]))

    return text


def append_evidence_sources(text: str, evidence_pack: EvidencePack) -> str:
    if not evidence_pack.sources:
        return text
    lines = [text.rstrip(), "", "## 原始证据索引", ""]
    for source in evidence_pack.sources:
        title = source.title or "(无标题)"
        url = f" — {source.url}" if source.url else ""
        lines.append(f"- [{source.source_id}] {title}{url}")
    return "\n".join(lines).rstrip()
