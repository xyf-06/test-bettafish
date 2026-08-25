"""Deterministic, self-contained HTML report assembly."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Mapping, Optional

from ReportEngine.errors import ReportEngineError
from ReportEngine.report_outline import Applicability, ReportOutline, SectionDecision
from ReportEngine.section_contracts import SectionGenerationResult
from ReportEngine.source_catalog import ReportSourceCatalog, SourceFragment
from ReportEngine.verified_datasets import VerifiedDatasetRegistry

from .chart_renderer import ChartRenderer


@dataclass(frozen=True)
class ReportRenderContext:
    query: str
    outline: ReportOutline
    decisions: Mapping[str, SectionDecision]
    sections: Mapping[str, SectionGenerationResult]
    catalog: ReportSourceCatalog
    datasets: VerifiedDatasetRegistry
    generated_at: str


@dataclass(frozen=True)
class RenderManifest:
    section_ids: tuple[str, ...]
    source_refs: tuple[str, ...]
    table_dataset_ids: tuple[str, ...]
    chart_dataset_ids: tuple[str, ...]
    applicable_required_section_ids: tuple[str, ...]
    renderer_version: str


class HTMLReportRenderer:
    """Render a verified report using fixed local assets and deterministic order."""

    def __init__(self, renderer_version: str, chart_renderer: Optional[ChartRenderer] = None):
        if type(renderer_version) is not str or not renderer_version.strip():
            raise ValueError("renderer_version must be a non-empty string")
        self.renderer_version = renderer_version
        self.chart_renderer = chart_renderer or ChartRenderer()

    def render(self, context: ReportRenderContext):
        self._validate_context(context)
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
                if decision.status in (Applicability.APPLICABLE, Applicability.SYSTEM_REQUIRED):
                    raise ReportEngineError("HTML_ASSEMBLY_INVALID", "required applicable section is absent")
                continue
            if decision.status not in (Applicability.APPLICABLE, Applicability.SYSTEM_REQUIRED):
                continue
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
            sections_html.append(
                '<section id="{}" data-section-id="{}"><h2>{} {}</h2>{}{}</section>'.format(
                    section_id,
                    section_id,
                    escape(result.section_id, quote=True),
                    escape(result.title, quote=True),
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
        required = tuple(
            item.section_id
            for item in context.outline.sections
            if item.required_when_applicable
            and context.decisions[item.section_id].status
            in (Applicability.APPLICABLE, Applicability.SYSTEM_REQUIRED)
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
        if type(context.outline) is not ReportOutline:
            raise ValueError("render context outline is invalid")
        if type(context.catalog) is not ReportSourceCatalog:
            raise ValueError("render context catalog is invalid")
        if type(context.datasets) is not VerifiedDatasetRegistry:
            raise ValueError("render context datasets are invalid")
        for value in (context.query, context.generated_at):
            if type(value) is not str or not value.strip():
                raise ValueError("render context text is invalid")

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
            '<span class="source-ref" data-source-ref="{}">{}</span>'.format(
                escape(ref, quote=True), escape(ref, quote=True)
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
        css = (
            "body{font-family:system-ui,sans-serif;margin:0;color:#172033;background:#f7f8fa;line-height:1.65}"
            "body[data-theme=dark]{color:#e5e7eb;background:#111827}header,main,footer{max-width:1040px;margin:auto;padding:24px}"
            "section{padding:18px 0;border-top:1px solid #d7dce2}.block-recommendation{border-left:4px solid #d97706;padding-left:12px}"
            "table{border-collapse:collapse;width:100%;display:block;overflow:auto}th,td{border:1px solid #cbd5e1;padding:8px;text-align:left}"
            ".report-chart{display:block;width:100%;height:auto;min-height:260px}.toolbar{display:flex;gap:8px;flex-wrap:wrap}"
            "@media print{.toolbar,#back-top{display:none}body{background:#fff;color:#000}}"
        )
        script = (
            "document.getElementById('theme-toggle').addEventListener('click',function(){document.body.dataset.theme=document.body.dataset.theme==='dark'?'light':'dark'});"
            "document.getElementById('print-report').addEventListener('click',function(){window.print()});"
            "document.getElementById('back-top').addEventListener('click',function(){window.scrollTo({top:0,behavior:'smooth'})});"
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
            css,
            escape(context.query, quote=True),
            escape(context.generated_at, quote=True),
            toc,
            len(context.catalog.fragments),
            len(context.datasets.all()),
            sections_html,
            sources_html,
            escape(self.renderer_version, quote=True),
            script,
        )


__all__ = ["HTMLReportRenderer", "RenderManifest", "ReportRenderContext"]
