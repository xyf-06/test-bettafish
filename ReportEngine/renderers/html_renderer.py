"""Deterministic, self-contained HTML report assembly."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape
from types import MappingProxyType
from typing import Mapping, Optional

from ReportEngine.errors import ReportEngineError
from ReportEngine.report_outline import Applicability, ReportOutline, SectionDecision
from ReportEngine.section_contracts import (
    SectionGenerationResult,
    SectionValidationContext,
)
from ReportEngine.source_catalog import ReportSourceCatalog, SourceFragment
from ReportEngine.validators.section_validator import SectionValidator
from ReportEngine.verified_datasets import VerifiedDatasetRegistry

from .chart_renderer import ChartRenderer


_SECTION_ID_RE = re.compile(r"[0-9]+\.[0-9]+\Z", re.ASCII)
_SOURCE_REF_RE = re.compile(r"[QMIF][1-9][0-9]*\Z", re.ASCII)
_DATASET_ID_RE = re.compile(r"D[1-9][0-9]*\Z", re.ASCII)
_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z", re.ASCII)

MAX_RENDER_SECTIONS = 256
MAX_RENDER_BLOCKS = 4096
MAX_RENDER_TEXT_CHARS = 2_000_000
MAX_DATASET_ROWS = 5_000
MAX_RENDER_CELLS = 100_000
MAX_HTML_BYTES = 10 * 1024 * 1024

FIXED_REPORT_CSS = (
    "body{font-family:system-ui,sans-serif;margin:0;color:#172033;background:#f7f8fa;line-height:1.65}"
    "body[data-theme=dark]{color:#e5e7eb;background:#111827}header,main,footer{max-width:1040px;margin:auto;padding:24px}"
    "section{padding:18px 0;border-top:1px solid #d7dce2}.block-recommendation{border-left:4px solid #d97706;padding-left:12px}"
    "table{border-collapse:collapse;width:100%;display:block;overflow:auto}th,td{border:1px solid #cbd5e1;padding:8px;text-align:left}"
    ".report-chart{display:block;width:100%;height:auto;min-height:260px}.toolbar{display:flex;gap:8px;flex-wrap:wrap}"
    "@media print{.toolbar,#back-top{display:none}body{background:#fff;color:#000}}"
)
FIXED_REPORT_SCRIPT = (
    "document.getElementById('theme-toggle').addEventListener('click',function(){document.body.dataset.theme=document.body.dataset.theme==='dark'?'light':'dark'});"
    "document.getElementById('print-report').addEventListener('click',function(){window.print()});"
    "document.getElementById('back-top').addEventListener('click',function(){window.scrollTo({top:0,behavior:'smooth'})});"
)


def _safe_scalar(value, field_name: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError("{} must be a trimmed non-empty string".format(field_name))
    if any(
        ord(character) <= 0x1F
        or 0x7F <= ord(character) <= 0x9F
        or 0xD800 <= ord(character) <= 0xDFFF
        or (ord(character) & 0xFFFF) in (0xFFFE, 0xFFFF)
        or 0xFDD0 <= ord(character) <= 0xFDEF
        for character in value
    ):
        raise ValueError("{} contains prohibited characters".format(field_name))
    return value


def _version(value, field_name: str) -> str:
    value = _safe_scalar(value, field_name)
    if _VERSION_RE.fullmatch(value) is None:
        raise ValueError("{} must be an ASCII version identifier".format(field_name))
    return value


def _mapping(value, field_name: str):
    if type(value) not in (dict, MappingProxyType):
        raise ValueError("{} must be an exact dict or mapping proxy".format(field_name))
    return dict(value)


def _identifier_tuple(
    value, field_name: str, pattern, *, unique: bool
) -> tuple[str, ...]:
    if type(value) not in (list, tuple):
        raise ValueError("{} must be a list or tuple".format(field_name))
    values = tuple(value)
    if any(type(item) is not str or pattern.fullmatch(item) is None for item in values):
        raise ValueError("{} contains an invalid identifier".format(field_name))
    if unique and len(values) != len(set(values)):
        raise ValueError("{} must contain unique identifiers".format(field_name))
    return values


def _context_text_values(context):
    yield context.query
    yield context.generated_at
    yield context.renderer_version
    yield context.outline.template_id
    yield context.outline.template_name
    yield context.outline.version
    for section in context.outline.sections:
        yield section.section_id
        yield section.title
        if section.parent_id is not None:
            yield section.parent_id
        yield from section.evidence_facets
        yield from section.allowed_content_types
        yield from section.allowed_chart_types
    for decision in context.decisions.values():
        yield decision.section_id
        yield decision.reason
        yield from decision.source_refs
    for result in context.sections.values():
        yield result.section_id
        yield result.title
        for block in result.blocks:
            yield block.type
            yield block.text
            yield from block.source_refs
        for request in result.table_requests:
            yield request.dataset_id
            yield request.title
            yield from request.visible_columns
        for request in result.chart_requests:
            yield request.dataset_id
            yield request.chart_type
            yield request.title
    for fragment in context.catalog.fragments:
        yield fragment.source_ref
        yield fragment.engine
        if fragment.source_file is not None:
            yield fragment.source_file
        yield from fragment.heading_path
        yield fragment.content
        yield from fragment.upstream_citations
        yield from fragment.evidence_ids
    for dataset in context.datasets.all():
        yield dataset.dataset_id
        yield dataset.title
        yield from dataset.columns
        for row in dataset.rows:
            yield from row
        yield from dataset.labels
        yield dataset.unit
        yield dataset.series_name
        yield from dataset.source_refs
        yield dataset.extraction_method
        yield dataset.content_digest


def _validate_resource_bounds(context) -> None:
    if len(context.outline.sections) > MAX_RENDER_SECTIONS:
        raise ValueError("render context exceeds section limit")
    if sum(len(result.blocks) for result in context.sections.values()) > MAX_RENDER_BLOCKS:
        raise ValueError("render context exceeds block limit")

    cells = 0
    for dataset in context.datasets.all():
        if len(dataset.rows) > MAX_DATASET_ROWS:
            raise ValueError("render context exceeds dataset row limit")
        cells += sum(len(row) for row in dataset.rows)
        if cells > MAX_RENDER_CELLS:
            raise ValueError("render context exceeds cell limit")

    text_chars = 0
    for value in _context_text_values(context):
        text_chars += len(value)
        if text_chars > MAX_RENDER_TEXT_CHARS:
            raise ValueError("render context exceeds text limit")


def _html_size(html_text: str) -> int:
    if len(html_text) > MAX_HTML_BYTES:
        return len(html_text)
    try:
        return len(html_text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ReportEngineError(
            "HTML_ASSEMBLY_INVALID", "HTML output contains invalid text"
        ) from exc


def _require_html_size(html_text: str) -> None:
    if _html_size(html_text) > MAX_HTML_BYTES:
        raise ReportEngineError(
            "HTML_ASSEMBLY_INVALID", "HTML output exceeds size limit"
        )


@dataclass(frozen=True)
class ReportRenderContext:
    query: str
    outline: ReportOutline
    decisions: Mapping[str, SectionDecision]
    sections: Mapping[str, SectionGenerationResult]
    catalog: ReportSourceCatalog
    datasets: VerifiedDatasetRegistry
    generated_at: str
    renderer_version: str

    def __post_init__(self) -> None:
        query = _safe_scalar(self.query, "query")
        generated_at = _safe_scalar(self.generated_at, "generated_at")
        renderer_version = _version(self.renderer_version, "renderer_version")
        if type(self.outline) is not ReportOutline:
            raise ValueError("outline must be an exact ReportOutline")
        if type(self.catalog) is not ReportSourceCatalog:
            raise ValueError("catalog must be an exact ReportSourceCatalog")
        if type(self.datasets) is not VerifiedDatasetRegistry:
            raise ValueError("datasets must be an exact VerifiedDatasetRegistry")

        decisions = _mapping(self.decisions, "decisions")
        sections = _mapping(self.sections, "sections")
        outline_ids = tuple(section.section_id for section in self.outline.sections)
        for key, decision in decisions.items():
            if type(key) is not str or type(decision) is not SectionDecision:
                raise ValueError("decisions must map exact strings to SectionDecision values")
            if key != decision.section_id:
                raise ValueError("decision key must match its section ID")
        if set(decisions) != set(outline_ids):
            raise ValueError("decisions must exactly cover the outline")
        for key, result in sections.items():
            if type(key) is not str or type(result) is not SectionGenerationResult:
                raise ValueError("sections must map exact strings to SectionGenerationResult values")
            if key != result.section_id:
                raise ValueError("section key must match its result section ID")
            if key not in decisions:
                raise ValueError("section result must belong to the outline")
        known_source_refs = {
            fragment.source_ref for fragment in self.catalog.fragments
        }
        if any(
            source_ref not in known_source_refs
            for decision in decisions.values()
            for source_ref in decision.source_refs
        ):
            raise ValueError("decision source reference is absent from catalog")

        object.__setattr__(self, "query", query)
        object.__setattr__(self, "generated_at", generated_at)
        object.__setattr__(self, "renderer_version", renderer_version)
        object.__setattr__(
            self,
            "decisions",
            MappingProxyType({section_id: decisions[section_id] for section_id in outline_ids}),
        )
        object.__setattr__(
            self,
            "sections",
            MappingProxyType(
                {
                    section_id: sections[section_id]
                    for section_id in outline_ids
                    if section_id in sections
                }
            ),
        )
        _validate_resource_bounds(self)


@dataclass(frozen=True)
class RenderManifest:
    section_ids: tuple[str, ...]
    source_refs: tuple[str, ...]
    table_dataset_ids: tuple[str, ...]
    chart_dataset_ids: tuple[str, ...]
    applicable_required_section_ids: tuple[str, ...]
    renderer_version: str

    def __post_init__(self) -> None:
        section_ids = _identifier_tuple(
            self.section_ids, "section_ids", _SECTION_ID_RE, unique=True
        )
        source_refs = _identifier_tuple(
            self.source_refs, "source_refs", _SOURCE_REF_RE, unique=True
        )
        table_dataset_ids = _identifier_tuple(
            self.table_dataset_ids, "table_dataset_ids", _DATASET_ID_RE, unique=False
        )
        chart_dataset_ids = _identifier_tuple(
            self.chart_dataset_ids, "chart_dataset_ids", _DATASET_ID_RE, unique=False
        )
        required_ids = _identifier_tuple(
            self.applicable_required_section_ids,
            "applicable_required_section_ids",
            _SECTION_ID_RE,
            unique=True,
        )
        if not set(required_ids) <= set(section_ids):
            raise ValueError("required section IDs must be rendered section IDs")
        object.__setattr__(self, "section_ids", section_ids)
        object.__setattr__(self, "source_refs", source_refs)
        object.__setattr__(self, "table_dataset_ids", table_dataset_ids)
        object.__setattr__(self, "chart_dataset_ids", chart_dataset_ids)
        object.__setattr__(self, "applicable_required_section_ids", required_ids)
        object.__setattr__(
            self,
            "renderer_version",
            _version(self.renderer_version, "renderer_version"),
        )


class HTMLReportRenderer:
    """Render a verified report using fixed local assets and deterministic order."""

    def __init__(
        self, renderer_version: str, chart_renderer: Optional[ChartRenderer] = None
    ):
        self.renderer_version = _version(renderer_version, "renderer_version")
        canonical_chart_renderer = ChartRenderer()
        if chart_renderer is None:
            chart_renderer = canonical_chart_renderer
        elif type(chart_renderer) is not ChartRenderer:
            raise ValueError("chart_renderer must be an exact ChartRenderer")
        elif (
            chart_renderer.width != canonical_chart_renderer.width
            or chart_renderer.height != canonical_chart_renderer.height
            or chart_renderer.palette != canonical_chart_renderer.palette
        ):
            raise ValueError("chart_renderer must use canonical configuration")
        self.chart_renderer = chart_renderer

    def render(self, context: ReportRenderContext):
        self._validate_context(context)
        if context.renderer_version != self.renderer_version:
            raise ReportEngineError(
                "HTML_ASSEMBLY_INVALID", "renderer version differs from context"
            )
        self._validate_sections(context)
        sections_html = []
        rendered_sections = []
        rendered_sources = set()
        table_dataset_ids = []
        chart_dataset_ids = []

        for outline_section in context.outline.sections:
            result = context.sections.get(outline_section.section_id)
            decision = context.decisions.get(outline_section.section_id)
            if decision is None:
                raise ReportEngineError("HTML_ASSEMBLY_INVALID", "section decision is missing")
            if result is None:
                if self._is_required(outline_section, decision):
                    raise ReportEngineError("HTML_ASSEMBLY_INVALID", "required applicable section is absent")
                continue
            if decision.status not in (Applicability.APPLICABLE, Applicability.SYSTEM_REQUIRED):
                raise ReportEngineError("HTML_ASSEMBLY_INVALID", "non-applicable section result is present")
            if result.section_id != outline_section.section_id or result.title != outline_section.title:
                raise ReportEngineError("HTML_ASSEMBLY_INVALID", "section result differs from outline")

            blocks = []
            for block in result.blocks:
                refs = []
                for ref in block.source_refs:
                    try:
                        context.catalog.fragment(ref)
                    except KeyError as exc:
                        raise ReportEngineError("HTML_ASSEMBLY_INVALID", "unknown source reference") from exc
                    rendered_sources.add(ref)
                    safe_ref = escape(ref, quote=True)
                    refs.append(
                        '<a class="source-ref" data-source-ref="{}" href="#source-{}">[{}]</a>'.format(
                            safe_ref, safe_ref, escape(ref, quote=True)
                        )
                    )
                label = '<strong>建议：</strong>' if block.type == "recommendation" else ""
                suffix = (" " + " ".join(refs)) if refs else ""
                blocks.append(
                    '<p class="block block-{}">{}{}</p>'.format(
                        escape(block.type, quote=True), label, escape(block.text, quote=True) + suffix
                    )
                )

            assets = []
            for request in result.table_requests:
                dataset = self._dataset_or_none(context.datasets, request.dataset_id)
                if dataset is None:
                    raise ReportEngineError("CHART_DATA_UNVERIFIED", "table requested unknown dataset")
                if not set(request.visible_columns) <= set(dataset.columns):
                    raise ReportEngineError("CHART_DATA_UNVERIFIED", "table requested unknown columns")
                assets.append(self._table(request, dataset))
                table_dataset_ids.append(request.dataset_id)
                rendered_sources.update(dataset.source_refs)

            for request in result.chart_requests:
                dataset = self._dataset_or_none(context.datasets, request.dataset_id)
                if dataset is None:
                    raise ReportEngineError("CHART_DATA_UNVERIFIED", "chart requested unknown dataset")
                if request.chart_type not in outline_section.allowed_chart_types:
                    raise ReportEngineError("CHART_DATA_UNVERIFIED", "chart type is not allowed for section")
                assets.append(self.chart_renderer.render(request, context.datasets))
                chart_dataset_ids.append(request.dataset_id)
                rendered_sources.update(dataset.source_refs)

            section_id = escape(result.section_id, quote=True)
            heading_tag = "h2" if outline_section.parent_id is None else "h3"
            sections_html.append(
                '<section id="{}" data-section-id="{}"><{}>{} {}</{}>{}{}</section>'.format(
                    section_id,
                    section_id,
                    heading_tag,
                    escape(result.section_id, quote=True),
                    escape(result.title, quote=True),
                    heading_tag,
                    "".join(blocks),
                    "".join(assets),
                )
            )
            rendered_sections.append(result.section_id)

        for ref in tuple(rendered_sources):
            try:
                context.catalog.fragment(ref)
            except KeyError as exc:
                raise ReportEngineError("HTML_ASSEMBLY_INVALID", "unknown rendered source") from exc
        sources_html = "".join(
            self._source_entry(context.catalog.fragment(ref))
            for ref in sorted(rendered_sources)
        )
        html_text = self._document(context, "".join(sections_html), sources_html)
        _require_html_size(html_text)
        required = tuple(
            item.section_id
            for item in context.outline.sections
            if self._is_required(item, context.decisions[item.section_id])
        )
        return html_text, RenderManifest(
            section_ids=tuple(rendered_sections),
            source_refs=tuple(sorted(rendered_sources)),
            table_dataset_ids=tuple(table_dataset_ids),
            chart_dataset_ids=tuple(chart_dataset_ids),
            applicable_required_section_ids=required,
            renderer_version=self.renderer_version,
        )

    @staticmethod
    def _validate_context(context: ReportRenderContext) -> None:
        if type(context) is not ReportRenderContext:
            raise ValueError("render requires ReportRenderContext")

    @classmethod
    def _validate_sections(cls, context: ReportRenderContext) -> None:
        factual_refs = set()
        system_results = []
        for outline_section in context.outline.sections:
            result = context.sections.get(outline_section.section_id)
            decision = context.decisions[outline_section.section_id]
            if result is None:
                continue
            if decision.status not in (
                Applicability.APPLICABLE,
                Applicability.SYSTEM_REQUIRED,
            ):
                raise ReportEngineError(
                    "HTML_ASSEMBLY_INVALID",
                    "non-applicable section result is present",
                )
            if decision.status is Applicability.SYSTEM_REQUIRED:
                system_results.append((outline_section, result))
                continue
            cls._validate_section_result(
                context,
                outline_section,
                result,
                frozenset(decision.source_refs),
            )
            factual_refs.update(
                ref
                for block in result.blocks
                if block.type == "fact"
                for ref in block.source_refs
            )

        allowed_system_refs = frozenset(factual_refs)
        for outline_section, result in system_results:
            cls._validate_section_result(
                context,
                outline_section,
                result,
                allowed_system_refs,
            )

        if not any(
            block.type == "fact" and block.source_refs
            for result in context.sections.values()
            for block in result.blocks
        ):
            raise ReportEngineError(
                "HTML_ASSEMBLY_INVALID",
                "report contains no sourced fact",
            )

    @staticmethod
    def _validate_section_result(
        context,
        outline_section,
        result,
        allowed_source_refs,
    ) -> None:
        allowed_datasets = tuple(
            dataset
            for dataset in context.datasets.all()
            if set(dataset.source_refs) <= allowed_source_refs
        )
        allowed_dataset_ids = frozenset(
            dataset.dataset_id for dataset in allowed_datasets
        )
        allowed_columns = {
            dataset.dataset_id: frozenset(dataset.columns)
            for dataset in allowed_datasets
        }
        validation_context = SectionValidationContext(
            expected_section_id=outline_section.section_id,
            expected_title=outline_section.title,
            allowed_source_refs=allowed_source_refs,
            allowed_dataset_ids=allowed_dataset_ids,
            allowed_table_columns=allowed_columns,
            allowed_chart_types=frozenset(outline_section.allowed_chart_types),
            allowed_content_types=frozenset(outline_section.allowed_content_types),
            requires_fact="fact" in outline_section.allowed_content_types,
        )
        SectionValidator.validate(result, validation_context)

    @staticmethod
    def _is_required(outline_section, decision: SectionDecision) -> bool:
        return decision.status is Applicability.SYSTEM_REQUIRED or (
            decision.status is Applicability.APPLICABLE
            and outline_section.required_when_applicable
        )

    @staticmethod
    def _dataset_or_none(registry: VerifiedDatasetRegistry, dataset_id: str):
        try:
            return registry.get(dataset_id)
        except ReportEngineError:
            return None

    @staticmethod
    def _table(request, dataset) -> str:
        visible = request.visible_columns or dataset.columns
        indexes = [dataset.columns.index(column) for column in visible]
        head = "".join("<th>{}</th>".format(escape(column, quote=True)) for column in visible)
        rows = "".join(
            "<tr>{}</tr>".format(
                "".join("<td>{}</td>".format(escape(row[index], quote=True)) for index in indexes)
            )
            for row in dataset.rows
        )
        source_refs = " ".join(
            '<a class="source-ref" data-source-ref="{}" href="#source-{}">{}</a>'.format(
                escape(ref, quote=True), escape(ref, quote=True), escape(ref, quote=True)
            )
            for ref in dataset.source_refs
        )
        return (
            '<figure class="report-table" data-dataset-id="{}"><figcaption>{}</figcaption>'
            '<table><thead><tr>{}</tr></thead><tbody>{}</tbody></table>'
            '<p>来源：{}</p></figure>'
        ).format(
            escape(dataset.dataset_id, quote=True),
            escape(request.title, quote=True),
            head,
            rows,
            source_refs,
        )

    @staticmethod
    def _source_entry(fragment: SourceFragment) -> str:
        heading = " / ".join(fragment.heading_path) or "未命名片段"
        upstream = ", ".join(fragment.upstream_citations) or "无上游短引用"
        evidence = ", ".join(fragment.evidence_ids) or "无永久 evidence_id"
        safe_ref = escape(fragment.source_ref, quote=True)
        return (
            '<li id="source-{}" data-source-ref="{}"><strong>{}</strong> · {} · {}；'
            '上游引用：{}；永久证据：{}</li>'
        ).format(
            safe_ref,
            safe_ref,
            escape(fragment.source_ref, quote=True),
            escape(fragment.engine, quote=True),
            escape(heading, quote=True),
            escape(upstream, quote=True),
            escape(evidence, quote=True),
        )

    def _document(self, context, sections_html, sources_html):
        toc = "".join(
            '<li><a href="#{}">{} {}</a></li>'.format(
                escape(section.section_id, quote=True),
                escape(section.section_id, quote=True),
                escape(section.title, quote=True),
            )
            for section in context.outline.sections
            if section.section_id in context.sections
            and context.decisions.get(section.section_id)
            and context.decisions[section.section_id].status
            in (Applicability.APPLICABLE, Applicability.SYSTEM_REQUIRED)
        )
        return (
            '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>{} - 舆情分析报告</title><style>{}</style></head><body>'
            '<header><h1>{}</h1><p>生成时间：{}</p><div class="toolbar">'
            '<button id="theme-toggle" type="button">切换主题</button><button id="print-report" type="button">打印</button>'
            '</div><nav aria-label="目录"><ol>{}</ol></nav></header>'
            '<main><aside><strong>证据范围：</strong>{} 个来源片段，{} 个已核验数据集。无可靠数值的章节不生成图表。</aside>{}'
            '<section id="source-index"><h2>来源索引与局限性</h2><ol>{}</ol></section></main>'
            '<button id="back-top" type="button">返回顶部</button><footer>Renderer v{}</footer>'
            '<script>{}</script></body></html>'
        ).format(
            escape(context.query, quote=True),
            FIXED_REPORT_CSS,
            escape(context.query, quote=True),
            escape(context.generated_at, quote=True),
            toc,
            len(context.catalog.fragments),
            len(context.datasets.all()),
            sections_html,
            sources_html,
            escape(self.renderer_version, quote=True),
            FIXED_REPORT_SCRIPT,
        )


__all__ = [
    "FIXED_REPORT_CSS",
    "FIXED_REPORT_SCRIPT",
    "HTMLReportRenderer",
    "MAX_DATASET_ROWS",
    "MAX_HTML_BYTES",
    "MAX_RENDER_BLOCKS",
    "MAX_RENDER_CELLS",
    "MAX_RENDER_SECTIONS",
    "MAX_RENDER_TEXT_CHARS",
    "RenderManifest",
    "ReportRenderContext",
]
