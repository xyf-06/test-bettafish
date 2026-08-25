"""Deterministic, self-contained SVG renderer for verified datasets."""

from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation
from typing import Iterable, List, Sequence, Tuple
from xml.sax.saxutils import escape

from ReportEngine.errors import ReportEngineError
from ReportEngine.section_contracts import ChartRequest
from ReportEngine.verified_datasets import (
    VerifiedDataset,
    VerifiedDatasetRegistry,
    _dataset_identity,
    _dataset_payload,
    _sha256,
)


_SVG_NS = "http://www.w3.org/2000/svg"
_SOURCE_REF_RE = re.compile(r"[QMIF][1-9][0-9]*\Z", re.ASCII)
_DATASET_ID_RE = re.compile(r"D[1-9][0-9]*\Z", re.ASCII)
_PALETTE = ("#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2")
_MAX_TEXT_LENGTH = 256
_MAX_LABELS = 32
_MAX_SOURCE_REFS = 32
_MAX_SOURCE_REF_LENGTH = 128
_VALID_EXTRACTION_METHODS = frozenset(("strict_markdown_table", "upstream_structured"))
_HEADER_RE = re.compile(
    r"(?P<series>.+?)[ \t]*(?:\((?P<ascii>[^()]*)\)|（(?P<full>[^（）]*)）)\Z"
)
_CANVAS_WIDTH = 720
_CANVAS_HEIGHT = 420


def _asset_error() -> ReportEngineError:
    return ReportEngineError(
        "ASSET_RENDER_FAILED",
        "Chart asset could not be rendered",
        retryable=False,
    )


def _esc(value: str) -> str:
    return escape(value, {"\"": "&quot;", "'": "&apos;"})


def _fmt(value: float) -> str:
    """Format numbers without exponent notation or locale dependence."""
    try:
        decimal = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("invalid SVG geometry")
    if not decimal.is_finite():
        raise ValueError("invalid SVG geometry")
    text = format(decimal, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("", "-0"):
        return "0"
    return text


def _safe_scalar(value: object) -> bool:
    if type(value) is not str or not value or value != value.strip():
        return False
    if len(value) > _MAX_TEXT_LENGTH:
        return False
    return not _has_prohibited_characters(value)


def _has_prohibited_characters(value: str) -> bool:
    for ch in value:
        codepoint = ord(ch)
        if (
            codepoint <= 0x1F
            or 0x7F <= codepoint <= 0x9F
            or 0xD800 <= codepoint <= 0xDFFF
            or (codepoint & 0xFFFF) in range(0xFDD0, 0xFDEF + 1)
            or (codepoint & 0xFFFF) in (0xFFFE, 0xFFFF)
        ):
            return True
    return False


def _safe_numeric_cell(value: object) -> bool:
    """Validate a numeric row cell without truncating finite large values."""
    return (
        type(value) is str
        and bool(value)
        and value == value.strip()
        and not _has_prohibited_characters(value)
    )


def _label(value: str, limit: int = 14) -> str:
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 3)] + "..."


def _canonical_number(value: float) -> str:
    """Match the stable decimal text used for structured dataset rows."""
    text = format(Decimal(repr(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


class ChartRenderer:
    """Render verified chart data without external assets or runtime dependencies."""

    def __init__(self, width: int = 720, height: int = 420, palette: Sequence[str] = _PALETTE):
        if type(width) is not int or type(height) is not int or width != _CANVAS_WIDTH or height != _CANVAS_HEIGHT:
            raise ValueError("ChartRenderer dimensions are invalid")
        if type(palette) not in (tuple, list) or not palette:
            raise ValueError("ChartRenderer palette is invalid")
        colors = tuple(palette)
        if any(type(color) is not str or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color) for color in colors):
            raise ValueError("ChartRenderer palette is invalid")
        self._palette = colors

    @property
    def width(self) -> int:
        return _CANVAS_WIDTH

    @width.setter
    def width(self, value: int) -> None:
        # Keep the public compatibility attribute immutable at the contract value.
        return None

    @property
    def height(self) -> int:
        return _CANVAS_HEIGHT

    @height.setter
    def height(self, value: int) -> None:
        return None

    @property
    def palette(self) -> Tuple[str, ...]:
        return self._palette

    @palette.setter
    def palette(self, value: Sequence[str]) -> None:
        # Rendering always uses the constructor's copied tuple.
        return None

    def render(self, request: ChartRequest, registry: VerifiedDatasetRegistry) -> str:
        try:
            dataset = self._validated_dataset(request, registry)
            title = request.title
            source_refs = dataset.source_refs
            description = "数据来源：{}；数据集 {}；unit: {}".format(
                "、".join(source_refs), dataset.dataset_id, dataset.unit
            )
            parts: List[str] = [
                '<svg class="report-chart" role="img" data-dataset-id="{}" viewBox="0 0 {} {}" width="{}" height="{}" xmlns="{}">'.format(
                    _esc(dataset.dataset_id),
                    self.width,
                    self.height,
                    self.width,
                    self.height,
                    _SVG_NS,
                ),
                "<title>{}</title>".format(_esc(title)),
                "<desc>{}</desc>".format(_esc(description)),
            ]
            if request.chart_type == "bar":
                parts.append(self._bar(dataset))
            elif request.chart_type == "line":
                parts.append(self._line(dataset))
            else:
                parts.append(self._pie(dataset))
            parts.append(self._sources(source_refs))
            parts.append("</svg>")
            return "".join(parts)
        except ReportEngineError:
            raise _asset_error()
        except Exception:
            raise _asset_error()

    def _validated_dataset(self, request: ChartRequest, registry: VerifiedDatasetRegistry) -> VerifiedDataset:
        if type(request) is not ChartRequest or type(registry) is not VerifiedDatasetRegistry:
            raise _asset_error()
        if not _safe_scalar(request.dataset_id) or _DATASET_ID_RE.fullmatch(request.dataset_id) is None:
            raise _asset_error()
        if type(request.chart_type) is not str or request.chart_type not in ("bar", "line", "pie"):
            raise _asset_error()
        if not _safe_scalar(request.title):
            raise _asset_error()

        datasets = registry.datasets
        if type(datasets) is not tuple:
            raise _asset_error()
        if any(type(item) is not VerifiedDataset for item in datasets):
            raise _asset_error()
        # Recompute the registry digest so object.__setattr__ tampering cannot forge refs/data.
        expected_registry_digest = _sha256([_dataset_identity(item) for item in datasets])
        if type(registry.digest) is not str or registry.digest != expected_registry_digest:
            raise _asset_error()
        # Resolve only through the immutable canonical tuple. `_by_id` is a derived
        # cache and may have been tampered with after registry construction.
        dataset = next(
            (item for item in datasets if item.dataset_id == request.dataset_id),
            None,
        )
        if type(dataset) is not VerifiedDataset or dataset.dataset_id != request.dataset_id:
            raise _asset_error()
        self._validate_dataset_fields(dataset)
        if dataset.content_digest != _sha256(_dataset_payload(dataset)):
            raise _asset_error()
        if request.chart_type == "pie" and sum(dataset.values) <= 0:
            raise _asset_error()
        return dataset

    @staticmethod
    def _validate_dataset_fields(dataset: VerifiedDataset) -> None:
        if not _safe_scalar(dataset.dataset_id) or _DATASET_ID_RE.fullmatch(dataset.dataset_id) is None:
            raise _asset_error()
        if type(dataset.columns) is not tuple or len(dataset.columns) != 2:
            raise _asset_error()
        if (
            len(set(dataset.columns)) != len(dataset.columns)
            or any(type(column) is not str or not _safe_scalar(column) for column in dataset.columns)
        ):
            raise _asset_error()
        if type(dataset.extraction_method) is not str or dataset.extraction_method not in _VALID_EXTRACTION_METHODS:
            raise _asset_error()
        for field in (dataset.title, dataset.unit, dataset.series_name):
            if not _safe_scalar(field):
                raise _asset_error()
        if dataset.extraction_method == "upstream_structured":
            if dataset.columns != ("label", "{} ({})".format(dataset.series_name, dataset.unit)):
                raise _asset_error()
        else:
            # Structured extraction has a fixed ``label`` header; accepting it
            # under the markdown provenance marker would allow a forged method.
            if dataset.columns[0] == "label":
                raise _asset_error()
            header_match = _HEADER_RE.fullmatch(dataset.columns[1])
            if header_match is None:
                raise _asset_error()
            header_series = header_match.group("series").strip()
            header_unit = (
                header_match.group("ascii")
                if header_match.group("ascii") is not None
                else header_match.group("full")
            ).strip()
            if header_series != dataset.series_name or header_unit != dataset.unit:
                raise _asset_error()
        if type(dataset.labels) is not tuple or type(dataset.values) is not tuple:
            raise _asset_error()
        if len(dataset.labels) < 2 or len(dataset.labels) != len(dataset.values):
            raise _asset_error()
        if len(dataset.labels) > _MAX_LABELS:
            raise _asset_error()
        if any(not _safe_scalar(label) for label in dataset.labels):
            raise _asset_error()
        if type(dataset.rows) is not tuple or len(dataset.rows) != len(dataset.labels):
            raise _asset_error()
        for index, (row, label) in enumerate(zip(dataset.rows, dataset.labels)):
            if type(row) is not tuple or len(row) != 2:
                raise _asset_error()
            if not _safe_scalar(row[0]) or row[0] != label:
                raise _asset_error()
            if not _safe_numeric_cell(row[1]):
                raise _asset_error()
            try:
                if Decimal(row[1]) != Decimal(str(dataset.values[index])):
                    raise _asset_error()
                if (
                    dataset.extraction_method == "upstream_structured"
                    and row[1] != _canonical_number(dataset.values[index])
                ):
                    raise _asset_error()
            except (InvalidOperation, ValueError, TypeError):
                raise _asset_error()
        for value in dataset.values:
            if type(value) not in (int, float) or type(value) is bool:
                raise _asset_error()
            if not math.isfinite(float(value)) or float(value) < 0:
                raise _asset_error()
        if type(dataset.source_refs) is not tuple or not dataset.source_refs:
            raise _asset_error()
        if len(dataset.source_refs) > _MAX_SOURCE_REFS:
            raise _asset_error()
        if any(
            type(ref) is not str
            or len(ref) > _MAX_SOURCE_REF_LENGTH
            or _SOURCE_REF_RE.fullmatch(ref) is None
            for ref in dataset.source_refs
        ):
            raise _asset_error()
        if len(set(dataset.labels)) != len(dataset.labels) or len(set(dataset.source_refs)) != len(dataset.source_refs):
            raise _asset_error()

    def _frame(self, dataset: VerifiedDataset) -> str:
        return (
            '<g class="axes" aria-label="{}">'
            '<line x1="64" y1="330" x2="696" y2="330" stroke="#334155" stroke-width="1"/>'
            '<line x1="64" y1="64" x2="64" y2="330" stroke="#334155" stroke-width="1"/>'
            '<text x="68" y="50" class="axis-title">{}</text>'
            "</g>"
        ).format(_esc(dataset.series_name), _esc("{} ({})".format(dataset.series_name, dataset.unit)))

    def _ticks(self, maximum: float) -> str:
        safe_max = maximum if maximum > 0 else 1.0
        lines: List[str] = [
            '<text x="58" y="334" text-anchor="end" class="tick">0</text>'
        ]
        for index in range(1, 5):
            y = 330 - (266 * index / 5)
            value = safe_max * (index / 5.0)
            lines.append(
                '<line x1="64" y1="{}" x2="696" y2="{}" stroke="#e2e8f0" stroke-width="1"/>'
                '<text x="58" y="{}" text-anchor="end" class="tick">{}</text>'.format(
                    _fmt(y), _fmt(y), _fmt(y + 4), _fmt(value)
                )
            )
        return "".join(lines)

    def _bar(self, dataset: VerifiedDataset) -> str:
        values = [float(value) for value in dataset.values]
        maximum = max(values) if values else 0.0
        count = len(values)
        slot = 632.0 / count
        bar_width = min(72.0, slot * 0.62)
        parts = [self._frame(dataset), '<g class="grid">', self._ticks(maximum), "</g>", '<g class="bars">']
        scale = 266.0 / (maximum if maximum > 0 else 1.0)
        for index, (label, value) in enumerate(zip(dataset.labels, values)):
            x = 64 + slot * index + (slot - bar_width) / 2
            height = value * scale
            y = 330 - height
            color = self.palette[index % len(self.palette)]
            parts.append(
                '<rect class="bar" x="{}" y="{}" width="{}" height="{}" fill="{}" aria-label="{}: {} {}"/>'
                '<text class="value" x="{}" y="{}" text-anchor="middle">{} {}</text>'
                '<text class="label" x="{}" y="350" text-anchor="middle">{}</text>'.format(
                    _fmt(x), _fmt(y), _fmt(bar_width), _fmt(height), color,
                    _esc(_label(label)), _fmt(value), _esc(dataset.unit),
                    _fmt(x + bar_width / 2), _fmt(max(62, y - 6)), _fmt(value), _esc(dataset.unit),
                    _fmt(x + bar_width / 2), _esc(_label(label)),
                )
            )
        parts.append("</g>")
        return "".join(parts)

    def _line(self, dataset: VerifiedDataset) -> str:
        values = [float(value) for value in dataset.values]
        maximum = max(values) if values else 0.0
        count = len(values)
        step = 632.0 / (count - 1)
        scale = 266.0 / (maximum if maximum > 0 else 1.0)
        points = [(64 + index * step, 330 - value * scale) for index, value in enumerate(values)]
        point_text = " ".join("{},{}".format(_fmt(x), _fmt(y)) for x, y in points)
        parts = [self._frame(dataset), '<g class="grid">', self._ticks(maximum), "</g>"]
        parts.append('<polyline class="line" fill="none" stroke="{}" stroke-width="3" points="{}" aria-label="{}"/>'.format(
            self.palette[0], point_text, _esc(dataset.series_name)
        ))
        for index, ((x, y), label, value) in enumerate(zip(points, dataset.labels, values)):
            parts.append(
                '<circle class="point" cx="{}" cy="{}" r="4" fill="{}" aria-label="{}: {} {}"/>'
                '<text class="label" x="{}" y="350" text-anchor="middle">{}</text>'
                '<text class="value" x="{}" y="{}" text-anchor="middle">{} {}</text>'.format(
                    _fmt(x), _fmt(y), self.palette[index % len(self.palette)], _esc(_label(label)), _fmt(value), _esc(dataset.unit),
                    _fmt(x), _esc(_label(label)), _fmt(x), _fmt(max(62, y - 8)), _fmt(value), _esc(dataset.unit)
                )
            )
        return "".join(parts)

    def _pie(self, dataset: VerifiedDataset) -> str:
        values = [float(value) for value in dataset.values]
        total = sum(values)
        if not math.isfinite(total) or total <= 0:
            raise _asset_error()
        cx, cy, radius = 238.0, 202.0, 124.0
        angle = -math.pi / 2
        parts = ['<g class="pie" aria-label="{}">'.format(_esc(dataset.series_name))]
        legend_y = 86.0
        for index, (label, value) in enumerate(zip(dataset.labels, values)):
            if value > 0:
                span = (value / total) * math.tau
                start = angle
                end = angle + span
                if span >= math.tau - 1e-9:
                    path = "M {} {} A {} {} 0 1 1 {} {} A {} {} 0 1 1 {} {} Z".format(
                        _fmt(cx), _fmt(cy - radius), _fmt(radius), _fmt(radius), _fmt(cx), _fmt(cy + radius),
                        _fmt(radius), _fmt(radius), _fmt(cx), _fmt(cy - radius)
                    )
                else:
                    sx, sy = cx + radius * math.cos(start), cy + radius * math.sin(start)
                    ex, ey = cx + radius * math.cos(end), cy + radius * math.sin(end)
                    large = 1 if span > math.pi else 0
                    path = "M {} {} L {} {} A {} {} 0 {} 1 {} {} Z".format(
                        _fmt(cx), _fmt(cy), _fmt(sx), _fmt(sy), _fmt(radius), _fmt(radius), large, _fmt(ex), _fmt(ey)
                    )
                parts.append('<path class="slice" d="{}" fill="{}" aria-label="{}: {} {}"/>'.format(
                    path, self.palette[index % len(self.palette)], _esc(_label(label)), _fmt(value), _esc(dataset.unit)
                ))
                angle = end
            parts.append(
                '<rect class="legend-swatch" x="430" y="{}" width="12" height="12" fill="{}"/>'
                '<text class="legend" x="450" y="{}">{}: {} {}</text>'.format(
                    _fmt(legend_y - 10), self.palette[index % len(self.palette)], _fmt(legend_y),
                    _esc(_label(label, 18)), _fmt(value), _esc(dataset.unit)
                )
            )
            legend_y += 30
        parts.append("</g>")
        return "".join(parts)

    @staticmethod
    def _sources(source_refs: Iterable[str]) -> str:
        return '<g class="sources" aria-label="数据来源">{}</g>'.format(
            "".join(
                '<text class="source-ref" data-source-ref="{}" x="64" y="400">数据来源：{}</text>'.format(
                    _esc(ref), _esc(ref)
                )
                for ref in source_refs
            )
        )


__all__ = ["ChartRenderer"]
