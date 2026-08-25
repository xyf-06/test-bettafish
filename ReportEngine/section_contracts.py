"""Strict immutable contracts for one generated report section."""

import json
import re
from collections.abc import Mapping as MappingABC
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, FrozenSet, Mapping, Tuple

from ReportEngine.errors import ReportEngineError

_SECTION_ID_RE = re.compile(r"^[1-9]\d*\.(?:0|[1-9]\d*)$", re.ASCII)
_SOURCE_REF_RE = re.compile(r"^[QMIF][1-9]\d*$", re.ASCII)
_DATASET_ID_RE = re.compile(r"^D[1-9]\d*$", re.ASCII)
_CONTENT_TYPES = ("fact", "interpretation", "recommendation", "limitation")
_CHART_TYPES = ("bar", "line", "pie")
_STRICT_SCALAR_SCHEMA_PATTERN = (
    r"^(?![\s\S]*[\x00-\x1F\x7F-\x9F\uD800-\uDFFF])" r"\S(?:[\s\S]*\S)?$"
)
_CONTENT_TEXT_SCHEMA_PATTERN = (
    r"^(?=[\s\S]*\S)"
    r"(?![\s\S]*[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F\uD800-\uDFFF])"
    r"[\s\S]+$"
)


SECTION_RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "section_id": {
            "type": "string",
            "pattern": r"^[1-9][0-9]*\.(?:0|[1-9][0-9]*)$",
        },
        "title": {
            "type": "string",
            "minLength": 1,
            "pattern": _STRICT_SCALAR_SCHEMA_PATTERN,
        },
        "blocks": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": list(_CONTENT_TYPES)},
                    "text": {
                        "type": "string",
                        "minLength": 1,
                        "pattern": _CONTENT_TEXT_SCHEMA_PATTERN,
                    },
                    "source_refs": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "pattern": r"^[QMIF][1-9][0-9]*$",
                        },
                        "uniqueItems": True,
                    },
                },
                "required": ["type", "text", "source_refs"],
                "additionalProperties": False,
            },
        },
        "table_requests": {
            "type": "array",
            "uniqueItems": True,
            "items": {
                "type": "object",
                "properties": {
                    "dataset_id": {
                        "type": "string",
                        "pattern": r"^D[1-9][0-9]*$",
                    },
                    "title": {
                        "type": "string",
                        "minLength": 1,
                        "pattern": _STRICT_SCALAR_SCHEMA_PATTERN,
                    },
                    "visible_columns": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "minLength": 1,
                            "pattern": _STRICT_SCALAR_SCHEMA_PATTERN,
                        },
                        "minItems": 1,
                        "uniqueItems": True,
                    },
                },
                "required": ["dataset_id", "title", "visible_columns"],
                "additionalProperties": False,
            },
        },
        "chart_requests": {
            "type": "array",
            "uniqueItems": True,
            "items": {
                "type": "object",
                "properties": {
                    "dataset_id": {
                        "type": "string",
                        "pattern": r"^D[1-9][0-9]*$",
                    },
                    "chart_type": {"type": "string", "enum": list(_CHART_TYPES)},
                    "title": {
                        "type": "string",
                        "minLength": 1,
                        "pattern": _STRICT_SCALAR_SCHEMA_PATTERN,
                    },
                },
                "required": ["dataset_id", "chart_type", "title"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["section_id", "title", "blocks", "table_requests", "chart_requests"],
    "additionalProperties": False,
}


def _strict_scalar(value: Any, field_name: str) -> str:
    if type(value) is not str or not value or value.strip() != value:
        raise ValueError("{} must be a non-empty trimmed string".format(field_name))
    if any(_is_forbidden_character(character) for character in value):
        raise ValueError("{} contains a control character".format(field_name))
    return value


def _strict_content_text(value: Any) -> str:
    if type(value) is not str or not value or not value.strip():
        raise ValueError("text must be a non-empty string")
    if any(
        _is_forbidden_character(character, allowed_controls=("\n", "\r", "\t"))
        for character in value
    ):
        raise ValueError("text contains a control character")
    return value


def _is_forbidden_character(character: str, allowed_controls=()) -> bool:
    codepoint = ord(character)
    return (
        (codepoint < 32 and character not in allowed_controls)
        or 127 <= codepoint <= 159
        or 0xD800 <= codepoint <= 0xDFFF
    )


def _strict_tuple(
    value: Any, field_name: str, item_type: type, allow_empty: bool
) -> tuple:
    if type(value) not in (list, tuple):
        raise ValueError("{} must be a list or tuple".format(field_name))
    result = tuple(value)
    if not allow_empty and not result:
        raise ValueError("{} must not be empty".format(field_name))
    if any(type(item) is not item_type for item in result):
        raise ValueError("{} contains an invalid item".format(field_name))
    if len(result) != len(set(result)):
        raise ValueError("{} must not contain duplicates".format(field_name))
    return result


def _strict_string_tuple(
    value: Any, field_name: str, allow_empty: bool
) -> Tuple[str, ...]:
    result = _strict_tuple(value, field_name, str, allow_empty)
    return tuple(_strict_scalar(item, field_name) for item in result)


def _strict_frozenset(value: Any, field_name: str) -> FrozenSet[str]:
    if type(value) not in (list, tuple, set, frozenset):
        raise ValueError("{} must be a collection".format(field_name))
    items = tuple(value)
    if any(type(item) is not str for item in items):
        raise ValueError("{} contains an invalid item".format(field_name))
    if len(items) != len(set(items)):
        raise ValueError("{} must not contain duplicates".format(field_name))
    return frozenset(_strict_scalar(item, field_name) for item in items)


def _strict_table_columns(
    value: Any, allowed_dataset_ids: FrozenSet[str]
) -> Mapping[str, FrozenSet[str]]:
    if not isinstance(value, MappingABC):
        raise ValueError("allowed_table_columns must be a mapping")
    copied = {}
    for raw_dataset_id, raw_columns in value.items():
        dataset_id = _strict_scalar(raw_dataset_id, "allowed_table_columns dataset ID")
        if _DATASET_ID_RE.fullmatch(dataset_id) is None:
            raise ValueError("allowed_table_columns contains an invalid dataset ID")
        if dataset_id not in allowed_dataset_ids:
            raise ValueError("allowed_table_columns dataset IDs must be allowed")
        copied[dataset_id] = _strict_frozenset(
            raw_columns, "allowed_table_columns columns"
        )
    return MappingProxyType(copied)


@dataclass(frozen=True)
class ContentBlock:
    type: str
    text: str
    source_refs: Tuple[str, ...]

    def __post_init__(self) -> None:
        block_type = _strict_scalar(self.type, "type")
        if block_type not in _CONTENT_TYPES:
            raise ValueError("type is unsupported")
        text = _strict_content_text(self.text)
        source_refs = _strict_string_tuple(
            self.source_refs, "source_refs", allow_empty=True
        )
        if any(
            _SOURCE_REF_RE.fullmatch(source_ref) is None for source_ref in source_refs
        ):
            raise ValueError("source_refs contains an invalid source reference")
        object.__setattr__(self, "type", block_type)
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "source_refs", source_refs)


@dataclass(frozen=True)
class TableRequest:
    dataset_id: str
    title: str
    visible_columns: Tuple[str, ...]

    def __post_init__(self) -> None:
        dataset_id = _strict_scalar(self.dataset_id, "dataset_id")
        if _DATASET_ID_RE.fullmatch(dataset_id) is None:
            raise ValueError("dataset_id is invalid")
        title = _strict_scalar(self.title, "title")
        visible_columns = _strict_string_tuple(
            self.visible_columns, "visible_columns", allow_empty=False
        )
        object.__setattr__(self, "dataset_id", dataset_id)
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "visible_columns", visible_columns)


@dataclass(frozen=True)
class ChartRequest:
    dataset_id: str
    chart_type: str
    title: str

    def __post_init__(self) -> None:
        dataset_id = _strict_scalar(self.dataset_id, "dataset_id")
        if _DATASET_ID_RE.fullmatch(dataset_id) is None:
            raise ValueError("dataset_id is invalid")
        chart_type = _strict_scalar(self.chart_type, "chart_type")
        if chart_type not in _CHART_TYPES:
            raise ValueError("chart_type is unsupported")
        title = _strict_scalar(self.title, "title")
        object.__setattr__(self, "dataset_id", dataset_id)
        object.__setattr__(self, "chart_type", chart_type)
        object.__setattr__(self, "title", title)


@dataclass(frozen=True)
class SectionGenerationResult:
    section_id: str
    title: str
    blocks: Tuple[ContentBlock, ...]
    table_requests: Tuple[TableRequest, ...]
    chart_requests: Tuple[ChartRequest, ...]

    def __post_init__(self) -> None:
        section_id = _strict_scalar(self.section_id, "section_id")
        if _SECTION_ID_RE.fullmatch(section_id) is None:
            raise ValueError("section_id is invalid")
        title = _strict_scalar(self.title, "title")
        blocks = _strict_tuple(self.blocks, "blocks", ContentBlock, allow_empty=False)
        table_requests = _strict_tuple(
            self.table_requests, "table_requests", TableRequest, allow_empty=True
        )
        chart_requests = _strict_tuple(
            self.chart_requests, "chart_requests", ChartRequest, allow_empty=True
        )
        object.__setattr__(self, "section_id", section_id)
        object.__setattr__(self, "title", title)
        object.__setattr__(self, "blocks", blocks)
        object.__setattr__(self, "table_requests", table_requests)
        object.__setattr__(self, "chart_requests", chart_requests)


@dataclass(frozen=True)
class SectionValidationContext:
    expected_section_id: str
    expected_title: str
    allowed_source_refs: FrozenSet[str]
    allowed_dataset_ids: FrozenSet[str]
    allowed_table_columns: Mapping[str, FrozenSet[str]]
    allowed_chart_types: FrozenSet[str]
    allowed_content_types: FrozenSet[str]
    requires_fact: bool

    def __post_init__(self) -> None:
        section_id = _strict_scalar(self.expected_section_id, "expected_section_id")
        if _SECTION_ID_RE.fullmatch(section_id) is None:
            raise ValueError("expected_section_id is invalid")
        title = _strict_scalar(self.expected_title, "expected_title")
        source_refs = _strict_frozenset(self.allowed_source_refs, "allowed_source_refs")
        dataset_ids = _strict_frozenset(self.allowed_dataset_ids, "allowed_dataset_ids")
        table_columns = _strict_table_columns(self.allowed_table_columns, dataset_ids)
        chart_types = _strict_frozenset(self.allowed_chart_types, "allowed_chart_types")
        content_types = _strict_frozenset(
            self.allowed_content_types, "allowed_content_types"
        )
        if any(_SOURCE_REF_RE.fullmatch(item) is None for item in source_refs):
            raise ValueError("allowed_source_refs contains an invalid source reference")
        if any(_DATASET_ID_RE.fullmatch(item) is None for item in dataset_ids):
            raise ValueError("allowed_dataset_ids contains an invalid dataset ID")
        if not chart_types <= frozenset(_CHART_TYPES):
            raise ValueError("allowed_chart_types contains an unsupported chart type")
        if not content_types <= frozenset(_CONTENT_TYPES):
            raise ValueError(
                "allowed_content_types contains an unsupported content type"
            )
        if type(self.requires_fact) is not bool:
            raise ValueError("requires_fact must be a boolean")
        if not content_types:
            raise ValueError("allowed_content_types must not be empty")
        if not source_refs and "limitation" not in content_types:
            raise ValueError("cited content types need at least one source")
        if self.requires_fact and ("fact" not in content_types or not source_refs):
            raise ValueError("requires_fact needs fact content and at least one source")
        object.__setattr__(self, "expected_section_id", section_id)
        object.__setattr__(self, "expected_title", title)
        object.__setattr__(self, "allowed_source_refs", source_refs)
        object.__setattr__(self, "allowed_dataset_ids", dataset_ids)
        object.__setattr__(self, "allowed_table_columns", table_columns)
        object.__setattr__(self, "allowed_chart_types", chart_types)
        object.__setattr__(self, "allowed_content_types", content_types)


class _DuplicateJSONKey(ValueError):
    pass


def _object_without_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJSONKey("duplicate JSON key")
        result[key] = value
    return result


def _reject_json_constant(_value):
    raise ValueError("non-finite JSON number")


def _exact_object(value: Any, keys, field_name: str) -> dict:
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError("{} has invalid fields".format(field_name))
    return value


def _exact_list(value: Any, field_name: str) -> list:
    if type(value) is not list:
        raise ValueError("{} must be an array".format(field_name))
    return value


def parse_section_result(text: str) -> SectionGenerationResult:
    """Parse exactly one strict JSON object without exposing rejected content."""

    try:
        if type(text) is not str or not text.strip() or text.startswith("\ufeff"):
            raise ValueError("section result must be JSON text")
        raw = json.loads(
            text,
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
        root = _exact_object(
            raw,
            ("section_id", "title", "blocks", "table_requests", "chart_requests"),
            "section result",
        )
        blocks = tuple(
            ContentBlock(
                **_exact_object(item, ("type", "text", "source_refs"), "block")
            )
            for item in _exact_list(root["blocks"], "blocks")
        )
        tables = tuple(
            TableRequest(
                **_exact_object(
                    item, ("dataset_id", "title", "visible_columns"), "table request"
                )
            )
            for item in _exact_list(root["table_requests"], "table_requests")
        )
        charts = tuple(
            ChartRequest(
                **_exact_object(
                    item, ("dataset_id", "chart_type", "title"), "chart request"
                )
            )
            for item in _exact_list(root["chart_requests"], "chart_requests")
        )
        return SectionGenerationResult(
            section_id=root["section_id"],
            title=root["title"],
            blocks=blocks,
            table_requests=tables,
            chart_requests=charts,
        )
    except (TypeError, ValueError, json.JSONDecodeError, RecursionError):
        pass
    raise ReportEngineError(
        "SECTION_SCHEMA_INVALID",
        "Section output does not match the required JSON contract.",
        retryable=True,
    )


__all__ = [
    "SECTION_RESULT_SCHEMA",
    "ChartRequest",
    "ContentBlock",
    "SectionGenerationResult",
    "SectionValidationContext",
    "TableRequest",
    "parse_section_result",
]
