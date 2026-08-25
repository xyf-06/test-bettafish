"""Immutable, named inputs used by report generation."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from os import fspath
from types import MappingProxyType
from typing import Any, Optional

from InsightEngine.utils.query_contract import QueryContract


_REPORT_ENGINES = ("query", "media", "insight")
_SUPPORTED_ENGINES = _REPORT_ENGINES + ("forum",)


@dataclass(frozen=True)
class SourceDocument:
    """Source text paired with the engine and optional upstream file."""

    engine: str
    content: str
    source_file: Optional[str] = None

    def __post_init__(self) -> None:
        if self.engine not in _SUPPORTED_ENGINES:
            raise ValueError("SourceDocument engine must be query, media, insight, or forum")
        if not isinstance(self.content, str):
            raise ValueError("SourceDocument content must be a string")
        if self.source_file is not None:
            try:
                source_file = fspath(self.source_file)
            except TypeError as exc:
                raise ValueError("SourceDocument source_file must be a string or path") from exc
            if not isinstance(source_file, str):
                raise ValueError("SourceDocument source_file must be a string or path")
            object.__setattr__(self, "source_file", source_file)


@dataclass(frozen=True)
class ReportInputBundle:
    """Validated report inputs with fixed engine names rather than list positions."""

    query: str
    query_contract: QueryContract
    reports: Mapping[str, SourceDocument]
    forum: SourceDocument
    selected_template: str

    def __post_init__(self) -> None:
        if not isinstance(self.query, str):
            raise ValueError("ReportInputBundle query must be a string")
        if not isinstance(self.query_contract, QueryContract):
            raise ValueError("ReportInputBundle query_contract must be a QueryContract")
        if self.query_contract.original_query != self.query:
            raise ValueError("ReportInputBundle query_contract original_query must match query")
        if not isinstance(self.selected_template, str):
            raise ValueError("ReportInputBundle selected_template must be a string")
        if not isinstance(self.reports, Mapping):
            raise ValueError("ReportInputBundle reports must be a mapping")

        copied_reports = dict(self.reports)
        if set(copied_reports) != set(_REPORT_ENGINES):
            raise ValueError("ReportInputBundle reports must contain query, media, and insight")
        for engine in _REPORT_ENGINES:
            document = copied_reports[engine]
            if not isinstance(document, SourceDocument) or document.engine != engine:
                raise ValueError("ReportInputBundle report document engines must match their keys")
        if not isinstance(self.forum, SourceDocument) or self.forum.engine != "forum":
            raise ValueError("ReportInputBundle forum must be a forum SourceDocument")
        object.__setattr__(self, "reports", MappingProxyType(copied_reports))

    @classmethod
    def from_legacy(
        cls,
        query: str,
        reports: Sequence[Any],
        forum_logs: Any,
        selected_template: str,
    ) -> "ReportInputBundle":
        """Convert the legacy Query/Media/Insight positional inputs once."""

        if isinstance(reports, (str, bytes, bytearray)) or not isinstance(reports, Sequence):
            raise ValueError("legacy reports must be a sequence of exactly three items")
        if len(reports) != 3:
            raise ValueError("legacy reports must contain exactly three items")
        if not isinstance(query, str):
            raise ValueError("ReportInputBundle query must be a string")

        named_reports = {
            engine: _legacy_document(engine, value)
            for engine, value in zip(_REPORT_ENGINES, reports)
        }
        return cls(
            query=query,
            query_contract=QueryContract.from_query(query),
            reports=named_reports,
            forum=_legacy_document("forum", forum_logs),
            selected_template=selected_template,
        )


def _legacy_document(engine: str, value: Any) -> SourceDocument:
    if isinstance(value, SourceDocument):
        return SourceDocument(engine, value.content, value.source_file)

    content = value
    source_file = None
    if isinstance(value, Mapping):
        if "content" in value:
            content = value["content"]
        source_file = _mapping_source_file(value)
    elif hasattr(value, "content"):
        content = value.content
        source_file = _attribute_source_file(value)

    return SourceDocument(engine, str(content), source_file)


def _mapping_source_file(value: Mapping[str, Any]) -> Any:
    for key in ("source_file", "path", "file_path", "file"):
        if key in value and value[key] is not None:
            return value[key]
    return None


def _attribute_source_file(value: Any) -> Any:
    for name in ("source_file", "path", "file_path", "file"):
        candidate = getattr(value, name, None)
        if candidate is not None:
            return candidate
    return None
