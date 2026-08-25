"""Immutable registry for chart and table data backed by catalog evidence."""

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Optional, Tuple

from ReportEngine.errors import ReportEngineError
from ReportEngine.source_catalog import ReportSourceCatalog, SourceFragment


_DATASET_ID_RE = re.compile(r"D[1-9][0-9]*\Z", re.ASCII)
_SOURCE_REF_RE = re.compile(r"[QMIF][1-9][0-9]*\Z", re.ASCII)
_DIGEST_RE = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_NUMBER_RE = re.compile(
    r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?\Z", re.ASCII
)
_DIVIDER_CELL_RE = re.compile(r":?-{3,}:?\Z", re.ASCII)
_UNIT_HEADER_RE = re.compile(
    r"(?P<series>.+?)[ \t]*(?:\((?P<ascii>[^()]*)\)|（(?P<full>[^（）]*)）)\Z"
)
_EXTRACTION_METHODS = frozenset(
    ("strict_markdown_table", "upstream_structured")
)
_STRUCTURED_KEYS = frozenset(
    ("title", "labels", "values", "unit", "series_name", "source_refs")
)
_PERCENT_TOLERANCE = 0.01


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _valid_scalar(value: Any, field_name: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(
            "VerifiedDataset {} must be a trimmed non-empty string".format(field_name)
        )
    if any(
        ord(character) <= 0x1F
        or 0x7F <= ord(character) <= 0x9F
        or 0xD800 <= ord(character) <= 0xDFFF
        for character in value
    ):
        raise ValueError("VerifiedDataset {} contains prohibited characters".format(field_name))
    return value


def _freeze_strings(
    value: Any, field_name: str, *, nonempty: bool = False
) -> Tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError("VerifiedDataset {} must be an iterable of strings".format(field_name))
    try:
        values = tuple(value)
    except TypeError as exc:
        raise ValueError(
            "VerifiedDataset {} must be an iterable of strings".format(field_name)
        ) from exc
    if nonempty and not values:
        raise ValueError("VerifiedDataset {} must not be empty".format(field_name))
    return tuple(_valid_scalar(item, field_name) for item in values)


def _freeze_rows(value: Any) -> Tuple[Tuple[str, str], ...]:
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError("VerifiedDataset rows must be an iterable of rows")
    try:
        raw_rows = tuple(value)
    except TypeError as exc:
        raise ValueError("VerifiedDataset rows must be an iterable of rows") from exc
    if len(raw_rows) < 2:
        raise ValueError("VerifiedDataset rows must contain at least two rows")
    rows = []
    for raw_row in raw_rows:
        if isinstance(raw_row, (str, bytes, bytearray)):
            raise ValueError("VerifiedDataset rows must contain two-cell rows")
        try:
            row = tuple(raw_row)
        except TypeError as exc:
            raise ValueError("VerifiedDataset rows must contain two-cell rows") from exc
        if len(row) != 2:
            raise ValueError("VerifiedDataset rows must contain two-cell rows")
        rows.append(
            (
                _valid_scalar(row[0], "rows"),
                _valid_scalar(row[1], "rows"),
            )
        )
    return tuple(rows)


def _freeze_values(value: Any) -> Tuple[float, ...]:
    if isinstance(value, (str, bytes, bytearray)):
        raise ValueError("VerifiedDataset values must be an iterable of numbers")
    try:
        raw_values = tuple(value)
    except TypeError as exc:
        raise ValueError("VerifiedDataset values must be an iterable of numbers") from exc
    values = []
    for raw_value in raw_values:
        if type(raw_value) not in (int, float):
            raise ValueError("VerifiedDataset values must contain exact int or float values")
        try:
            number = float(raw_value)
        except (OverflowError, ValueError) as exc:
            raise ValueError("VerifiedDataset values must be finite and non-negative") from exc
        if not math.isfinite(number) or number < 0:
            raise ValueError("VerifiedDataset values must be finite and non-negative")
        if type(raw_value) is int and int(number) != raw_value:
            raise ValueError("VerifiedDataset integer values must convert to float exactly")
        values.append(number)
    return tuple(values)


def _parse_number(value: str) -> float:
    if not _NUMBER_RE.fullmatch(value):
        raise ValueError("numeric cells must use strict decimal syntax")
    normalized = value.replace(",", "")
    number = float(normalized)
    if not math.isfinite(number):
        raise ValueError("numeric cells must be finite")
    if Decimal(normalized) != Decimal(str(number)):
        raise ValueError("numeric cells must convert to float exactly")
    return number


def _dataset_payload(dataset: Any) -> Mapping[str, Any]:
    """Return the canonical content payload, excluding ID and derived digest."""

    return {
        "columns": list(dataset.columns),
        "extraction_method": dataset.extraction_method,
        "labels": list(dataset.labels),
        "rows": [list(row) for row in dataset.rows],
        "series_name": dataset.series_name,
        "source_refs": list(dataset.source_refs),
        "title": dataset.title,
        "unit": dataset.unit,
        "values": list(dataset.values),
    }


def _dataset_identity(dataset: "VerifiedDataset") -> Mapping[str, Any]:
    return {
        **_dataset_payload(dataset),
        "content_digest": dataset.content_digest,
        "dataset_id": dataset.dataset_id,
    }


@dataclass(frozen=True)
class VerifiedDataset:
    """A two-column dataset whose values and provenance are fully verified."""

    dataset_id: str
    title: str
    columns: Tuple[str, ...]
    rows: Tuple[Tuple[str, ...], ...]
    labels: Tuple[str, ...]
    values: Tuple[float, ...]
    unit: str
    series_name: str
    source_refs: Tuple[str, ...]
    extraction_method: str
    content_digest: str

    def __post_init__(self) -> None:
        if type(self.dataset_id) is not str or not _DATASET_ID_RE.fullmatch(
            self.dataset_id
        ):
            raise ValueError("VerifiedDataset dataset_id is invalid")
        object.__setattr__(self, "title", _valid_scalar(self.title, "title"))
        columns = _freeze_strings(self.columns, "columns", nonempty=True)
        if len(columns) != 2 or len(set(columns)) != 2:
            raise ValueError("VerifiedDataset columns must contain two unique columns")
        object.__setattr__(self, "columns", columns)

        rows = _freeze_rows(self.rows)
        object.__setattr__(self, "rows", rows)
        labels = _freeze_strings(self.labels, "labels", nonempty=True)
        if len(labels) < 2 or len(labels) != len(set(labels)):
            raise ValueError(
                "VerifiedDataset labels must be unique and contain at least two values"
            )
        object.__setattr__(self, "labels", labels)
        values = _freeze_values(self.values)
        object.__setattr__(self, "values", values)
        if len(rows) != len(labels) or len(labels) != len(values):
            raise ValueError("VerifiedDataset rows, labels, and values must align")
        if tuple(row[0] for row in rows) != labels:
            raise ValueError("VerifiedDataset row labels must match labels")
        try:
            row_values = tuple(_parse_number(row[1]) for row in rows)
        except (OverflowError, ValueError) as exc:
            raise ValueError("VerifiedDataset row values must be strict finite decimals") from exc
        if row_values != values:
            raise ValueError("VerifiedDataset row values must match values")

        unit = _valid_scalar(self.unit, "unit")
        if unit != "%" and unicodedata.normalize("NFKC", unit) == "%":
            raise ValueError("VerifiedDataset unit must use ASCII percent notation")
        object.__setattr__(self, "unit", unit)
        object.__setattr__(
            self, "series_name", _valid_scalar(self.series_name, "series_name")
        )
        source_refs = _freeze_strings(self.source_refs, "source_refs", nonempty=True)
        if len(source_refs) != len(set(source_refs)) or any(
            not _SOURCE_REF_RE.fullmatch(source_ref) for source_ref in source_refs
        ):
            raise ValueError("VerifiedDataset source_refs are invalid")
        object.__setattr__(self, "source_refs", source_refs)
        if self.extraction_method not in _EXTRACTION_METHODS:
            raise ValueError("VerifiedDataset extraction_method is invalid")
        if self.unit == "%" and abs(
            sum((Decimal(str(value)) for value in values), Decimal("0"))
            - Decimal("100")
        ) > Decimal(str(_PERCENT_TOLERANCE)):
            raise ValueError("VerifiedDataset percentage values must total 100")
        if type(self.content_digest) is not str or not _DIGEST_RE.fullmatch(
            self.content_digest
        ):
            raise ValueError("VerifiedDataset content_digest is invalid")
        if self.content_digest != _sha256(_dataset_payload(self)):
            raise ValueError("VerifiedDataset content_digest does not match content")


@dataclass(frozen=True)
class _DatasetCandidate:
    title: str
    columns: Tuple[str, ...]
    rows: Tuple[Tuple[str, ...], ...]
    labels: Tuple[str, ...]
    values: Tuple[float, ...]
    unit: str
    series_name: str
    source_refs: Tuple[str, ...]
    extraction_method: str


def _candidate_dataset(candidate: _DatasetCandidate, dataset_id: str) -> VerifiedDataset:
    return VerifiedDataset(
        dataset_id=dataset_id,
        content_digest=_sha256(_dataset_payload(candidate)),
        **candidate.__dict__,
    )


def _candidate_identity(candidate: _DatasetCandidate) -> str:
    return _canonical_json(_dataset_payload(_candidate_dataset(candidate, "D1")))


def _finalize_candidates(
    candidates: Iterable[_DatasetCandidate],
) -> Tuple[VerifiedDataset, ...]:
    accepted = []
    seen = set()
    for candidate in candidates:
        try:
            identity = _candidate_identity(candidate)
        except (TypeError, ValueError, OverflowError):
            continue
        if identity in seen:
            continue
        seen.add(identity)
        accepted.append(_candidate_dataset(candidate, "D{}".format(len(accepted) + 1)))
    return tuple(accepted)


@dataclass(frozen=True)
class VerifiedDatasetRegistry:
    """Ordered immutable collection of uniquely identified verified datasets."""

    datasets: Tuple[VerifiedDataset, ...] = ()
    digest: str = field(init=False)
    _by_id: Mapping[str, VerifiedDataset] = field(init=False, repr=False, compare=False)
    _columns: Mapping[str, frozenset] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if isinstance(self.datasets, (str, bytes, bytearray)):
            raise ValueError("VerifiedDatasetRegistry datasets must be an iterable")
        try:
            datasets = tuple(self.datasets)
        except TypeError as exc:
            raise ValueError("VerifiedDatasetRegistry datasets must be an iterable") from exc
        if any(type(dataset) is not VerifiedDataset for dataset in datasets):
            raise ValueError("VerifiedDatasetRegistry datasets must be VerifiedDatasets")
        identities = set()
        for index, dataset in enumerate(datasets, start=1):
            if dataset.dataset_id != "D{}".format(index):
                raise ValueError("VerifiedDatasetRegistry dataset IDs must be sequential")
            identity = _canonical_json(_dataset_payload(dataset))
            if identity in identities:
                raise ValueError("VerifiedDatasetRegistry dataset identities must be unique")
            identities.add(identity)
        object.__setattr__(self, "datasets", datasets)
        object.__setattr__(
            self,
            "digest",
            _sha256([_dataset_identity(item) for item in datasets]),
        )
        object.__setattr__(
            self,
            "_by_id",
            MappingProxyType({dataset.dataset_id: dataset for dataset in datasets}),
        )
        object.__setattr__(
            self,
            "_columns",
            MappingProxyType(
                {
                    dataset.dataset_id: frozenset(dataset.columns)
                    for dataset in datasets
                }
            ),
        )

    @classmethod
    def empty(cls) -> "VerifiedDatasetRegistry":
        return cls(())

    @classmethod
    def from_catalog(cls, catalog: ReportSourceCatalog) -> "VerifiedDatasetRegistry":
        _validate_catalog(catalog)
        return cls(_finalize_candidates(_table_candidates(catalog)))

    @classmethod
    def from_structured(
        cls, records: Iterable[Mapping[str, Any]], catalog: ReportSourceCatalog
    ) -> "VerifiedDatasetRegistry":
        _validate_catalog(catalog)
        candidates = _structured_candidates(records, catalog)
        return cls(_finalize_candidates(candidates))

    @classmethod
    def build(
        cls,
        catalog: ReportSourceCatalog,
        structured_records: Iterable[Mapping[str, Any]] = (),
    ) -> "VerifiedDatasetRegistry":
        _validate_catalog(catalog)
        structured = _structured_candidates(structured_records, catalog)
        tables = _table_candidates(catalog)
        return cls(_finalize_candidates((*structured, *tables)))

    def all(self) -> Tuple[VerifiedDataset, ...]:
        return self.datasets

    def get(self, dataset_id: str) -> VerifiedDataset:
        if type(dataset_id) is not str or not _DATASET_ID_RE.fullmatch(dataset_id):
            raise _unverified_error()
        dataset = self._by_id.get(dataset_id)
        if dataset is None:
            raise _unverified_error()
        return dataset

    def columns_for(self, dataset_id: str) -> frozenset:
        self.get(dataset_id)
        return self._columns[dataset_id]

    def allowed_table_columns(self) -> Mapping[str, frozenset]:
        return self._columns


def _unverified_error() -> ReportEngineError:
    return ReportEngineError(
        "CHART_DATA_UNVERIFIED",
        "Requested dataset is not verified",
        retryable=False,
    )


def _validate_catalog(catalog: Any) -> None:
    if type(catalog) is not ReportSourceCatalog:
        raise ValueError("verified dataset extraction requires a ReportSourceCatalog")


def _table_candidates(catalog: ReportSourceCatalog) -> Tuple[_DatasetCandidate, ...]:
    candidates = []
    for fragment in catalog.fragments:
        candidate = _table_candidate(fragment)
        if candidate is not None:
            candidates.append(candidate)
    return tuple(candidates)


def _split_table_row(line: str) -> Tuple[str, str]:
    value = line.strip()
    if not value or "|" not in value or "\\|" in value:
        raise ValueError("table row is ambiguous")
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    cells = tuple(cell.strip() for cell in value.split("|"))
    if len(cells) != 2 or not all(cells):
        raise ValueError("table rows must contain exactly two cells")
    return cells


def _table_candidate(fragment: SourceFragment) -> Optional[_DatasetCandidate]:
    try:
        content = fragment.content.strip()
        lines = tuple(content.splitlines())
        if len(lines) < 4 or any(not line.strip() for line in lines):
            return None
        columns = _split_table_row(lines[0])
        divider = _split_table_row(lines[1])
        if not all(_DIVIDER_CELL_RE.fullmatch(cell) for cell in divider):
            return None
        unit_match = _UNIT_HEADER_RE.fullmatch(columns[1])
        if unit_match is None:
            return None
        series_name = unit_match.group("series").strip()
        unit_value = (
            unit_match.group("ascii")
            if unit_match.group("ascii") is not None
            else unit_match.group("full")
        )
        unit = unit_value.strip()
        rows = tuple(_split_table_row(line) for line in lines[2:])
        labels = tuple(row[0] for row in rows)
        values = tuple(_parse_number(row[1]) for row in rows)
        title = (
            fragment.heading_path[-1]
            if fragment.heading_path
            else "Dataset {}".format(fragment.source_ref)
        )
        candidate = _DatasetCandidate(
            title=title,
            columns=columns,
            rows=rows,
            labels=labels,
            values=values,
            unit=unit,
            series_name=series_name,
            source_refs=(fragment.source_ref,),
            extraction_method="strict_markdown_table",
        )
        _candidate_dataset(candidate, "D1")
        return candidate
    except (TypeError, ValueError, OverflowError):
        return None


def _structured_candidates(
    records: Iterable[Mapping[str, Any]], catalog: ReportSourceCatalog
) -> Tuple[_DatasetCandidate, ...]:
    if isinstance(records, (str, bytes, bytearray, Mapping)):
        raise ValueError("structured records must be a non-mapping iterable")
    try:
        record_values = tuple(records)
    except TypeError as exc:
        raise ValueError("structured records must be a non-mapping iterable") from exc
    known_refs = frozenset(fragment.source_ref for fragment in catalog.fragments)
    candidates = []
    for record in record_values:
        candidate = _structured_candidate(record, known_refs)
        if candidate is not None:
            candidates.append(candidate)
    return tuple(candidates)


def _decimal_display(value: float) -> str:
    if value == 0:
        return "0"
    rendered = format(Decimal(repr(value)), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def _structured_candidate(
    record: Any, known_refs: frozenset
) -> Optional[_DatasetCandidate]:
    if not isinstance(record, Mapping) or set(record) != _STRUCTURED_KEYS:
        return None
    try:
        title = _valid_scalar(record["title"], "title")
        labels = _freeze_strings(record["labels"], "labels", nonempty=True)
        values = _freeze_values(record["values"])
        unit = _valid_scalar(record["unit"], "unit")
        series_name = _valid_scalar(record["series_name"], "series_name")
        source_refs = _freeze_strings(
            record["source_refs"], "source_refs", nonempty=True
        )
        rows = tuple(
            (label, _decimal_display(number))
            for label, number in zip(labels, values)
        )
        if any(source_ref not in known_refs for source_ref in source_refs):
            return None
        candidate = _DatasetCandidate(
            title=title,
            columns=("label", "{} ({})".format(series_name, unit)),
            rows=rows,
            labels=labels,
            values=values,
            unit=unit,
            series_name=series_name,
            source_refs=source_refs,
            extraction_method="upstream_structured",
        )
        _candidate_dataset(candidate, "D1")
        return candidate
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


__all__ = ["VerifiedDataset", "VerifiedDatasetRegistry"]
