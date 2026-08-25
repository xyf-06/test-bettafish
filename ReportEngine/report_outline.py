"""Versioned, immutable report outlines and evidence applicability decisions."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, Optional, Tuple

from ReportEngine.source_catalog import ReportSourceCatalog, SourceFragment


_SECTION_ID_RE = re.compile(r"^(?P<major>[1-9]\d*)\.(?P<minor>0|[1-9]\d*)$")
_SOURCE_REF_RE = re.compile(r"^[QMIF][1-9]\d*$")
_NUMBERED_HEADING_RE = re.compile(
    r"^(?P<marks>#{2,4})[ \t]+(?P<section_id>[1-9]\d*\.(?:0|[1-9]\d*))[ \t]+(?P<title>\S(?:.*\S)?)\s*$"
)
_ANY_NUMBERED_HEADING_RE = re.compile(r"^[ \t]*#{1,6}[ \t]+\d")
_ANY_CUSTOM_HEADING_RE = re.compile(r"^[ \t]*#{2,4}(?:[ \t]+.*)?$")
_HTML_TAG_RE = re.compile(r"<\s*/?\s*[A-Za-z][^>]*>", re.IGNORECASE)
_RAW_HTML_DECLARATION_RE = re.compile(r"<\s*!", re.IGNORECASE)
_PROCESSING_INSTRUCTION_RE = re.compile(r"<\s*\?", re.IGNORECASE)
_SCRIPT_TOKEN_RE = re.compile(r"<\s*/?\s*script\b", re.IGNORECASE)
_EVENT_HANDLER_RE = re.compile(r"\bon[A-Za-z]+\s*=", re.IGNORECASE)
_FENCED_BLOCK_RE = re.compile(r"^[ \t]{0,3}(?:`{3,}|~{3,})", re.MULTILINE)
_MARKDOWN_ESCAPED_PUNCTUATION_RE = re.compile(
    r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])"
)
_INLINE_RESOURCE_SYNTAX_RE = re.compile(r"\]\s*\(")
_REFERENCE_DEFINITION_RE = re.compile(r"^[ \t]{0,3}\[[^\r\n]*\]\s*:", re.MULTILINE)
_REMOTE_AUTOLINK_RE = re.compile(
    r"<\s*(?:[A-Za-z][A-Za-z0-9+.-]*:|//)[^>\r\n]*>", re.IGNORECASE
)

_CONTENT_TYPES = frozenset(("fact", "interpretation", "recommendation", "limitation"))
_CHART_TYPES = frozenset(("bar", "line", "pie"))
_BUILTIN_IDENTITIES = (
    ("brand_reputation", "企业品牌声誉分析报告模板"),
    ("periodic_monitoring", "日常或定期舆情监测报告模板"),
    ("public_hotspot", "社会公共热点事件分析报告模板"),
    ("competitive_landscape", "市场竞争格局舆情分析报告模板"),
    ("policy_industry", "特定政策或行业动态舆情分析报告"),
    ("crisis_response", "突发事件与危机公关舆情报告模板"),
)
_BUILTIN_MARKER = object()
_BUILTIN_DEFINITION_PATH = (
    Path(__file__).with_name("report_template") / "structured_templates.v1.json"
).resolve()
_BUILTIN_DEFINITION_CANONICAL_SHA256 = (
    "c2dd9f076e01b76ec7f8649f6df3473e0800e940783b07b2d90428846e497c5c"
)
_DEFINITION_KEYS = frozenset(("version", "templates"))
_TEMPLATE_KEYS = frozenset(("template_id", "template_name", "sections"))
_SECTION_KEYS = frozenset(
    (
        "section_id",
        "title",
        "parent_id",
        "required_when_applicable",
        "evidence_facets",
        "allowed_content_types",
        "allowed_chart_types",
    )
)
_DEFAULT_MAX_CATALOG_CHARS = 10_000_000
_SYSTEM_REASON = "Built-in summary section is generated after evidence evaluation."
_MATCH_REASON = "Catalog evidence matched the section facets."
_CHILD_REASON = "Applicable child sections supplied catalog evidence."
_NO_MATCH_REASON = "No catalog evidence matched the section facets."
_CUSTOM_TITLE_SUFFIXES = (
    "recommendation",
    "interpretation",
    "limitation",
    "analysis",
    "distribution",
    "建议",
    "分析",
    "总结",
    "概览",
    "表现",
    "反馈",
    "趋势",
    "分布",
    "对比",
    "评估",
    "研判",
    "追踪",
    "监测",
    "解读",
    "详情",
)
_CLAUSE_BOUNDARY_RE = re.compile(r"[，,。；;！？!?\r\n]")
_CHINESE_EVIDENCE_NOUNS = r"(?:数据|信息|统计|样本|记录|证据)"
_CHINESE_ABSENCE_BEFORE_RE = re.compile(
    r"(?:没有|暂无|缺少|无)\s*" + _CHINESE_EVIDENCE_NOUNS
    + r"(?:用于|关于|针对)?[^，,。；;！？!?\r\n]{0,12}$"
)
_CHINESE_ABSENCE_AFTER_RE = re.compile(
    r"^\s*(?:"
    + _CHINESE_EVIDENCE_NOUNS
    + r"(?:为|是)?(?:缺失|未获得|未采集|未提供|未披露|不可用)|"
    r"(?:没有|暂无|缺少|无)\s*"
    + _CHINESE_EVIDENCE_NOUNS
    + r")"
)
_CHINESE_DIRECT_MISSING_RE = re.compile(
    r"(?:没有|暂无|未获得|未采集|未提供|未披露|缺少|无)\s*$"
)
_CHINESE_FOLLOWING_EVIDENCE_NOUN_RE = re.compile(
    r"^[^，,。；;！？!?\r\n]{0,12}" + _CHINESE_EVIDENCE_NOUNS
)
_ENGLISH_EVIDENCE_NOUNS = r"(?:data|information|statistics|samples|records)"
_ENGLISH_ABSENCE_BEFORE_RE = re.compile(
    r"(?:\b(?:no|missing)\s+" + _ENGLISH_EVIDENCE_NOUNS
    + r"(?:\s+(?:for|on|about))?\s*)$",
    re.IGNORECASE,
)
_ENGLISH_ABSENCE_AFTER_RE = re.compile(
    r"^\s+(?:"
    r"(?:has|have|had)\s+no\s+" + _ENGLISH_EVIDENCE_NOUNS + r"|"
    + _ENGLISH_EVIDENCE_NOUNS
    + r"\s+(?:(?:is|are|was|were)\s+)?(?:not\s+available|unavailable|"
    r"not\s+provided|not\s+reported|not\s+collected|missing)|"
    r"(?:(?:is|are|was|were)\s+)?(?:not\s+available|unavailable|"
    r"not\s+provided|not\s+reported|missing)"
    r")\b",
    re.IGNORECASE,
)
_ENGLISH_DIRECT_MISSING_RE = re.compile(r"\b(?:no|missing)\s*$", re.IGNORECASE)
_ENGLISH_FOLLOWING_EVIDENCE_NOUN_RE = re.compile(
    r"^[a-z0-9 _-]{0,32}\b" + _ENGLISH_EVIDENCE_NOUNS + r"\b",
    re.IGNORECASE,
)
_CHINESE_CONTENT_ABSENCE_RE = re.compile(
    r"(?:"
    + _CHINESE_EVIDENCE_NOUNS
    + r"(?:为|是)?(?:缺失|未获得|未采集|未提供|未披露|不可用)|"
    r"(?:没有|暂无|缺少|无)\s*"
    + _CHINESE_EVIDENCE_NOUNS
    + r")"
)
_ENGLISH_CONTENT_ABSENCE_RE = re.compile(
    r"(?:\b" + _ENGLISH_EVIDENCE_NOUNS
    + r"\b\s+(?:(?:is|are|was|were)\s+)?(?:not\s+available|unavailable|"
    r"not\s+provided|not\s+reported|not\s+collected|missing)\b)|"
    r"^\s*(?:(?:has|have|had)\s+no\s+" + _ENGLISH_EVIDENCE_NOUNS + r"|"
    r"(?:(?:is|are|was|were)\s+)?(?:not\s+available|unavailable|"
    r"not\s+provided|not\s+reported|missing))\b",
    re.IGNORECASE,
)
_ADVERSATIVE_BOUNDARY_RE = re.compile(
    r"(?=(?:但是|然而|不过|但|(?<![A-Za-z0-9_])(?:but|however|yet)\b))",
    re.IGNORECASE,
)
_CONCRETE_STATISTIC_RE = re.compile(
    r"(?:\d{1,3}\s*[-–—至到]\s*\d{1,3}\s*岁)|"
    r"(?:占比\s*\d+(?:\.\d+)?)|"
    r"(?:\d+(?:\.\d+)?\s*(?:%|％|人|个|条|次|例|家|件|份|样本))",
    re.IGNORECASE,
)
_AGE_RANGE_RE = re.compile(
    r"\d{1,3}\s*[-–—至到]\s*\d{1,3}(?:\s*岁|\s*(?:year|yr)s?\b|\s+age\s+group\b)",
    re.IGNORECASE,
)
_AGE_FACET_RE = re.compile(r"年龄|人群|人口统计|\bage\b|\bdemographic", re.IGNORECASE)
_GENERIC_FACET_TOKENS = frozenset(
    ("data", "distribution", "analysis", "statistics", "statistic", "数据", "统计", "分析")
)


def _strict_string_tuple(value: Iterable[str], field_name: str, allow_empty: bool) -> Tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError("{} must be an iterable of strings".format(field_name))
    try:
        result = tuple(value)
    except TypeError as exc:
        raise ValueError("{} must be an iterable of strings".format(field_name)) from exc
    if not allow_empty and not result:
        raise ValueError("{} must not be empty".format(field_name))
    if not all(isinstance(item, str) and item.strip() == item and item for item in result):
        raise ValueError("{} must contain non-empty strings".format(field_name))
    if len(result) != len(set(result)):
        raise ValueError("{} must not contain duplicates".format(field_name))
    return result


def _title_evidence_facets(title: str) -> Tuple[str, ...]:
    facets = [title]
    value = title
    while value:
        folded = value.casefold()
        stripped = None
        for suffix in _CUSTOM_TITLE_SUFFIXES:
            folded_suffix = suffix.casefold()
            if not folded.endswith(folded_suffix) or len(value) <= len(suffix):
                continue
            prefix = value[: -len(suffix)]
            if suffix.isascii() and prefix[-1:].isalnum():
                continue
            stripped = prefix.rstrip(" /:-_")
            if stripped and stripped not in facets:
                facets.append(stripped)
                break
        if stripped is None or stripped == value:
            break
        value = stripped
    return tuple(facets)


def _normalize_markdown_punctuation(markdown: str) -> str:
    return _MARKDOWN_ESCAPED_PUNCTUATION_RE.sub(r"\1", markdown)


def _fragment_supports_facets(
    fragment: SourceFragment, searchable: str, facets: Iterable[str]
) -> bool:
    matched = False
    heading_matched = False
    heading_end = len(" ".join(fragment.heading_path))
    absent_spans = []
    for facet in sorted(facets, key=len, reverse=True):
        folded_facet = facet.casefold()
        for start, end in _facet_occurrences(searchable, folded_facet):
            matched = True
            if any(absent_start <= start and end <= absent_end for absent_start, absent_end in absent_spans):
                continue
            if heading_end and end <= heading_end:
                heading_matched = True
                continue
            if not _facet_occurrence_is_absent(searchable, start, end):
                return True
            absent_spans.append((start, end))
    if heading_matched and not _content_has_evidence_absence(fragment.content):
        return True
    return matched and _fragment_has_affirmative_evidence(fragment, facets)


def _content_has_evidence_absence(content: str) -> bool:
    return bool(
        _CHINESE_CONTENT_ABSENCE_RE.search(content)
        or _ENGLISH_CONTENT_ABSENCE_RE.search(content)
    )


def _facet_occurrences(text: str, folded_facet: str):
    if not folded_facet:
        return
    if folded_facet.isascii():
        pattern = re.compile(
            r"(?<![^\W_])" + re.escape(folded_facet) + r"(?![^\W_])"
        )
        for match in pattern.finditer(text):
            yield match.span()
        return
    cursor = 0
    while True:
        start = text.find(folded_facet, cursor)
        if start < 0:
            return
        end = start + len(folded_facet)
        yield start, end
        cursor = end


def _facet_occurrence_is_absent(text: str, start: int, end: int) -> bool:
    prefix = text[max(0, start - 48) : start]
    suffix = text[end : min(len(text), end + 48)]
    prefix = _CLAUSE_BOUNDARY_RE.split(prefix)[-1]
    suffix = _CLAUSE_BOUNDARY_RE.split(suffix)[0]
    return bool(
        _CHINESE_ABSENCE_BEFORE_RE.search(prefix)
        or _CHINESE_ABSENCE_AFTER_RE.search(suffix)
        or _ENGLISH_ABSENCE_BEFORE_RE.search(prefix)
        or _ENGLISH_ABSENCE_AFTER_RE.search(suffix)
        or (
            _ENGLISH_DIRECT_MISSING_RE.search(prefix)
            and _ENGLISH_FOLLOWING_EVIDENCE_NOUN_RE.search(suffix)
        )
        or (
            _CHINESE_DIRECT_MISSING_RE.search(prefix)
            and _CHINESE_FOLLOWING_EVIDENCE_NOUN_RE.search(suffix)
        )
    )


def _fragment_has_affirmative_evidence(
    fragment: SourceFragment, facets: Iterable[str]
) -> bool:
    facets = tuple(facets)
    subject_tokens = _facet_subject_tokens(facets)
    age_routed = any(_AGE_FACET_RE.search(facet) for facet in facets)
    clauses = (
        subclause
        for clause in _CLAUSE_BOUNDARY_RE.split(fragment.content)
        for subclause in _ADVERSATIVE_BOUNDARY_RE.split(clause)
    )
    for clause in clauses:
        if not clause.strip() or _clause_has_absent_facet(clause, facets):
            continue
        folded_clause = clause.casefold()
        clause_routes_facet = any(
            _text_matches_facet(folded_clause, token) for token in subject_tokens
        )
        age_semantic = age_routed and bool(_AGE_RANGE_RE.search(clause))
        if _CONCRETE_STATISTIC_RE.search(clause) and (
            clause_routes_facet or age_semantic
        ):
            return True
    return False


def _clause_has_absent_facet(clause: str, facets: Iterable[str]) -> bool:
    folded_clause = clause.casefold()
    for facet in sorted(facets, key=len, reverse=True):
        for start, end in _facet_occurrences(folded_clause, facet.casefold()):
            if _facet_occurrence_is_absent(folded_clause, start, end):
                return True
    return False


def _text_matches_facet(text: str, folded_facet: str) -> bool:
    return next(_facet_occurrences(text, folded_facet), None) is not None


def _facet_subject_tokens(facets: Iterable[str]) -> Tuple[str, ...]:
    tokens = []
    for facet in facets:
        for candidate in _title_evidence_facets(facet):
            folded = candidate.casefold()
            if (
                len(folded) >= 2
                and folded not in _GENERIC_FACET_TOKENS
                and folded not in tokens
            ):
                tokens.append(folded)
    return tuple(tokens)


@dataclass(frozen=True)
class OutlineSection:
    section_id: str
    title: str
    order: int
    parent_id: Optional[str]
    required_when_applicable: bool
    evidence_facets: Tuple[str, ...]
    allowed_content_types: Tuple[str, ...]
    allowed_chart_types: Tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.section_id, str) or not _SECTION_ID_RE.fullmatch(self.section_id):
            raise ValueError("OutlineSection section_id must use x.y numbering")
        if (
            not isinstance(self.title, str)
            or not self.title
            or self.title.strip() != self.title
            or any(ord(character) < 32 or ord(character) == 127 for character in self.title)
        ):
            raise ValueError("OutlineSection title must be a non-empty trimmed string")
        if type(self.order) is not int or self.order < 0:
            raise ValueError("OutlineSection order must be a non-negative integer")
        if self.parent_id is not None and (
            not isinstance(self.parent_id, str) or not _SECTION_ID_RE.fullmatch(self.parent_id)
        ):
            raise ValueError("OutlineSection parent_id must be a section ID or None")
        if type(self.required_when_applicable) is not bool:
            raise ValueError("OutlineSection required_when_applicable must be a boolean")
        facets = _strict_string_tuple(self.evidence_facets, "evidence_facets", allow_empty=False)
        content_types = _strict_string_tuple(
            self.allowed_content_types, "allowed_content_types", allow_empty=False
        )
        chart_types = _strict_string_tuple(
            self.allowed_chart_types, "allowed_chart_types", allow_empty=True
        )
        if not set(content_types) <= _CONTENT_TYPES:
            raise ValueError("OutlineSection contains an unsupported content type")
        if not set(chart_types) <= _CHART_TYPES:
            raise ValueError("OutlineSection contains an unsupported chart type")
        object.__setattr__(self, "evidence_facets", facets)
        object.__setattr__(self, "allowed_content_types", content_types)
        object.__setattr__(self, "allowed_chart_types", chart_types)


@dataclass(frozen=True)
class ReportOutline:
    template_id: str
    template_name: str
    version: str
    sections: Tuple[OutlineSection, ...]
    _builtin_marker: object = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for field_name in ("template_id", "template_name", "version"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value or value.strip() != value:
                raise ValueError("ReportOutline {} must be a non-empty trimmed string".format(field_name))
        if isinstance(self.sections, (str, bytes, bytearray)):
            raise ValueError("ReportOutline sections must be OutlineSections")
        try:
            sections = tuple(self.sections)
        except TypeError as exc:
            raise ValueError("ReportOutline sections must be OutlineSections") from exc
        if not sections or not all(type(section) is OutlineSection for section in sections):
            raise ValueError("ReportOutline sections must be non-empty OutlineSections")
        ids = [section.section_id for section in sections]
        orders = [section.order for section in sections]
        if len(ids) != len(set(ids)):
            raise ValueError("ReportOutline section IDs must be unique")
        if orders != list(range(len(sections))):
            raise ValueError("ReportOutline section order must be unique, contiguous, and declared")
        seen = set()
        last_major = 0
        last_minor = 0
        active_major = None
        for section in sections:
            match = _SECTION_ID_RE.fullmatch(section.section_id)
            major, minor = int(match.group("major")), int(match.group("minor"))
            if minor == 0:
                if section.parent_id is not None:
                    raise ValueError("Top-level sections cannot have parents")
                if major <= last_major:
                    raise ValueError("Top-level section IDs must increase")
                last_major, last_minor, active_major = major, 0, major
            else:
                expected_parent = "{}.0".format(major)
                if section.parent_id != expected_parent or expected_parent not in seen:
                    raise ValueError("Child sections must reference their declared x.0 parent")
                if active_major != major or minor <= last_minor:
                    raise ValueError("Child section IDs must increase within their parent")
                last_minor = minor
            seen.add(section.section_id)
        object.__setattr__(self, "sections", sections)

    def section(self, section_id: str) -> OutlineSection:
        for section in self.sections:
            if section.section_id == section_id:
                return section
        raise KeyError(section_id)

    def children_of(self, section_id: str) -> Tuple[OutlineSection, ...]:
        self.section(section_id)
        return tuple(section for section in self.sections if section.parent_id == section_id)


class Applicability(str, Enum):
    APPLICABLE = "applicable"
    NOT_APPLICABLE = "not_applicable"
    SYSTEM_REQUIRED = "system_required"


@dataclass(frozen=True)
class SectionDecision:
    section_id: str
    status: Applicability
    reason: str
    source_refs: Tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.section_id, str) or not _SECTION_ID_RE.fullmatch(self.section_id):
            raise ValueError("SectionDecision section_id must use x.y numbering")
        if type(self.status) is not Applicability:
            raise ValueError("SectionDecision status must be Applicability")
        if not isinstance(self.reason, str) or not self.reason or self.reason.strip() != self.reason:
            raise ValueError("SectionDecision reason must be a non-empty trimmed string")
        refs = _strict_string_tuple(self.source_refs, "source_refs", allow_empty=True)
        if not all(_SOURCE_REF_RE.fullmatch(ref) for ref in refs):
            raise ValueError("SectionDecision source_refs must be catalog reference IDs")
        if self.status is Applicability.APPLICABLE and not refs:
            raise ValueError("Applicable decisions require source references")
        if self.status is not Applicability.APPLICABLE and refs:
            raise ValueError("Only applicable decisions may contain source references")
        object.__setattr__(self, "source_refs", refs)


class TemplateCompiler:
    def __init__(self, definition_path=None, expected_version: str = "1") -> None:
        if definition_path is None:
            definition_path = _BUILTIN_DEFINITION_PATH
        try:
            path = Path(definition_path)
        except TypeError as exc:
            raise ValueError("definition_path must be path-like") from exc
        if not isinstance(expected_version, str) or not expected_version:
            raise ValueError("expected_version must be a non-empty string")
        self.definition_path = path
        self.expected_version = expected_version

    def load_builtin(self, name: str) -> ReportOutline:
        definition, trusted = self._load_definition()
        for template in definition["templates"]:
            if name in (template["template_id"], template["template_name"]):
                return self._compile_template(
                    template, definition["version"], trusted=trusted
                )
        raise KeyError(name)

    def compile_custom(self, markdown: str) -> ReportOutline:
        if not isinstance(markdown, str):
            raise ValueError("custom Markdown must be a string")
        self._reject_unsafe_markdown(markdown)
        parsed = []
        for raw_line in markdown.splitlines():
            line = raw_line.rstrip("\r")
            match = _NUMBERED_HEADING_RE.fullmatch(line)
            if match:
                section_id = match.group("section_id")
                title = match.group("title")
                level = len(match.group("marks"))
                minor = int(section_id.split(".", 1)[1])
                if (minor == 0 and level != 2) or (minor != 0 and level == 2):
                    raise ValueError("custom section heading level does not match its hierarchy")
                parsed.append((section_id, title))
                continue
            if _ANY_NUMBERED_HEADING_RE.match(line) or _ANY_CUSTOM_HEADING_RE.fullmatch(line):
                raise ValueError("custom Markdown contains a malformed numbered heading")
        if not parsed:
            raise ValueError("custom Markdown contains no numbered sections")
        sections = []
        for order, (section_id, title) in enumerate(parsed):
            major, minor = section_id.split(".", 1)
            sections.append(
                OutlineSection(
                    section_id=section_id,
                    title=title,
                    order=order,
                    parent_id=None if minor == "0" else "{}.0".format(major),
                    required_when_applicable=True,
                    evidence_facets=_title_evidence_facets(title),
                    allowed_content_types=("fact", "interpretation", "recommendation", "limitation"),
                    allowed_chart_types=(),
                )
            )
        return ReportOutline("custom", "custom", "1", tuple(sections))

    def _load_definition(self) -> Tuple[Mapping, bool]:
        try:
            with self.definition_path.open("r", encoding="utf-8") as stream:
                definition = json.load(stream)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("structured template definition could not be loaded") from exc
        if type(definition) is not dict or set(definition) != _DEFINITION_KEYS:
            raise ValueError("structured template definition has invalid top-level fields")
        if type(definition["version"]) is not str or definition["version"] != self.expected_version:
            raise ValueError("structured template definition version does not match")
        templates = definition["templates"]
        if type(templates) is not list or len(templates) != len(_BUILTIN_IDENTITIES):
            raise ValueError("structured template definition must contain exactly six templates")
        identities = []
        for template in templates:
            self._validate_template_mapping(template)
            identities.append((template["template_id"], template["template_name"]))
            self._compile_template(template, definition["version"])
        if len(set(item[0] for item in identities)) != len(identities):
            raise ValueError("template IDs must be unique")
        if len(set(item[1] for item in identities)) != len(identities):
            raise ValueError("template names must be unique")
        if set(identities) != set(_BUILTIN_IDENTITIES):
            raise ValueError("structured template definition contains unexpected templates")
        bundled = self.definition_path.resolve() == _BUILTIN_DEFINITION_PATH
        digest = hashlib.sha256(
            json.dumps(
                definition,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        if bundled and digest != _BUILTIN_DEFINITION_CANONICAL_SHA256:
            raise ValueError("bundled structured template definition digest does not match")
        return definition, bundled

    @staticmethod
    def _validate_template_mapping(template) -> None:
        if type(template) is not dict or set(template) != _TEMPLATE_KEYS:
            raise ValueError("template definition has invalid fields")
        for field_name in ("template_id", "template_name"):
            value = template[field_name]
            if type(value) is not str or not value or value.strip() != value:
                raise ValueError("template identity fields must be non-empty strings")
        if type(template["sections"]) is not list or not template["sections"]:
            raise ValueError("template sections must be a non-empty list")

    @staticmethod
    def _compile_template(
        template, version: str, trusted: bool = False
    ) -> ReportOutline:
        sections = []
        for order, raw in enumerate(template["sections"]):
            if type(raw) is not dict or set(raw) != _SECTION_KEYS:
                raise ValueError("section definition has invalid fields")
            if type(raw["evidence_facets"]) is not list:
                raise ValueError("section evidence_facets must be a list")
            if type(raw["allowed_content_types"]) is not list:
                raise ValueError("section allowed_content_types must be a list")
            if type(raw["allowed_chart_types"]) is not list:
                raise ValueError("section allowed_chart_types must be a list")
            if raw["parent_id"] is not None and type(raw["parent_id"]) is not str:
                raise ValueError("section parent_id must be a string or null")
            sections.append(
                OutlineSection(
                    section_id=raw["section_id"],
                    title=raw["title"],
                    order=order,
                    parent_id=raw["parent_id"],
                    required_when_applicable=raw["required_when_applicable"],
                    evidence_facets=tuple(raw["evidence_facets"]),
                    allowed_content_types=tuple(raw["allowed_content_types"]),
                    allowed_chart_types=tuple(raw["allowed_chart_types"]),
                )
            )
        outline = ReportOutline(
            template_id=template["template_id"],
            template_name=template["template_name"],
            version=version,
            sections=tuple(sections),
        )
        if trusted:
            object.__setattr__(outline, "_builtin_marker", _BUILTIN_MARKER)
        return outline

    @staticmethod
    def _reject_unsafe_markdown(markdown: str) -> None:
        normalized = _normalize_markdown_punctuation(markdown)
        if (
            _HTML_TAG_RE.search(normalized)
            or _RAW_HTML_DECLARATION_RE.search(normalized)
            or _PROCESSING_INSTRUCTION_RE.search(normalized)
            or _SCRIPT_TOKEN_RE.search(normalized)
        ):
            raise ValueError("custom Markdown cannot contain HTML")
        if re.search(r"javascript\s*:", normalized, re.IGNORECASE):
            raise ValueError("custom Markdown cannot contain executable resources")
        if _EVENT_HANDLER_RE.search(normalized):
            raise ValueError("custom Markdown cannot contain event handlers")
        if _FENCED_BLOCK_RE.search(normalized):
            raise ValueError("custom Markdown cannot contain fenced blocks")
        if (
            _INLINE_RESOURCE_SYNTAX_RE.search(normalized)
            or _REFERENCE_DEFINITION_RE.search(normalized)
            or _REMOTE_AUTOLINK_RE.search(normalized)
        ):
            raise ValueError("custom Markdown cannot contain resource syntax")


class SectionApplicabilityEvaluator:
    def __init__(self, max_catalog_chars: int = _DEFAULT_MAX_CATALOG_CHARS) -> None:
        if type(max_catalog_chars) is not int or max_catalog_chars <= 0:
            raise ValueError("max_catalog_chars must be a positive integer")
        self.max_catalog_chars = max_catalog_chars

    def evaluate(
        self, outline: ReportOutline, catalog: ReportSourceCatalog
    ) -> Mapping[str, SectionDecision]:
        if type(outline) is not ReportOutline:
            raise ValueError("evaluate requires a ReportOutline")
        if type(catalog) is not ReportSourceCatalog:
            raise ValueError("evaluate requires a ReportSourceCatalog")
        search_cache = self._build_search_cache(catalog)
        decisions = {}
        builtin = outline._builtin_marker is _BUILTIN_MARKER
        known_order = {fragment.source_ref: index for index, fragment in enumerate(catalog.fragments)}
        for section in reversed(outline.sections):
            if builtin and section.section_id in ("1.0", "1.1", "1.2", "1.3"):
                decision = SectionDecision(
                    section.section_id, Applicability.SYSTEM_REQUIRED, _SYSTEM_REASON, ()
                )
            else:
                direct_refs = tuple(
                    fragment.source_ref
                    for fragment, searchable in search_cache
                    if _fragment_supports_facets(
                        fragment, searchable, section.evidence_facets
                    )
                )
                child_decisions = tuple(
                    decisions[child.section_id] for child in outline.children_of(section.section_id)
                )
                child_refs = tuple(
                    ref
                    for child in child_decisions
                    if child.status is Applicability.APPLICABLE
                    for ref in child.source_refs
                )
                refs = tuple(
                    sorted(set((*direct_refs, *child_refs)), key=known_order.__getitem__)
                )
                if refs:
                    reason = _CHILD_REASON if child_refs else _MATCH_REASON
                    decision = SectionDecision(
                        section.section_id, Applicability.APPLICABLE, reason, refs
                    )
                else:
                    decision = SectionDecision(
                        section.section_id, Applicability.NOT_APPLICABLE, _NO_MATCH_REASON, ()
                    )
            decisions[section.section_id] = decision
        ordered = {section.section_id: decisions[section.section_id] for section in outline.sections}
        return MappingProxyType(ordered)

    def _build_search_cache(
        self, catalog: ReportSourceCatalog
    ) -> Tuple[Tuple[SourceFragment, str], ...]:
        total_chars = 0
        entries = []
        for fragment in catalog.fragments:
            total_chars += len(fragment.content) + sum(
                len(heading) for heading in fragment.heading_path
            )
            if total_chars > self.max_catalog_chars:
                raise ValueError("catalog exceeds max_catalog_chars")
            searchable = " ".join(
                (*fragment.heading_path, fragment.content)
            ).casefold()
            entries.append((fragment, searchable))
        return tuple(entries)
