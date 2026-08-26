from dataclasses import FrozenInstanceError, replace

import pytest
from bs4 import BeautifulSoup

from ReportEngine.errors import ReportEngineError
from ReportEngine.renderers.html_renderer import (
    HTMLReportRenderer,
    RenderManifest,
    ReportRenderContext,
)
from ReportEngine.report_outline import Applicability, OutlineSection, ReportOutline, SectionDecision
from ReportEngine.section_contracts import ChartRequest, ContentBlock, SectionGenerationResult
from tests.report_engine.render_fixtures import make_render_context


def test_renderer_builds_complete_offline_html_and_escapes_model_text():
    context = make_render_context(model_text="<script>alert(1)</script>")
    html_text, manifest = HTMLReportRenderer(renderer_version="1").render(context)
    soup = BeautifulSoup(html_text, "lxml")
    assert html_text.lower().startswith("<!doctype html>")
    assert html_text.rstrip().endswith("</html>")
    assert soup.find("script", string="alert(1)") is None
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text
    assert soup.select_one('[data-section-id="4.1"]')
    assert soup.select_one('[data-source-ref]')
    assert not soup.find("canvas")
    assert not soup.find(src=lambda value: value and value.startswith(("http://", "https://", "//")))
    assert manifest.section_ids == ("4.1",)


def test_no_verified_dataset_omits_charts_but_keeps_grounded_text():
    context = make_render_context(with_dataset=False)
    html_text, manifest = HTMLReportRenderer(renderer_version="1").render(context)
    assert "样本中出现" in html_text
    assert not BeautifulSoup(html_text, "lxml").select("svg.report-chart")
    assert manifest.chart_dataset_ids == ()


def test_render_context_copies_mappings_and_is_deeply_immutable():
    original = make_render_context()
    decisions = dict(original.decisions)
    sections = dict(original.sections)
    context = ReportRenderContext(
        query=original.query,
        outline=original.outline,
        decisions=decisions,
        sections=sections,
        catalog=original.catalog,
        datasets=original.datasets,
        generated_at=original.generated_at,
        renderer_version="1",
    )

    decisions.clear()
    sections.clear()

    assert tuple(context.decisions) == ("4.0", "4.1")
    assert tuple(context.sections) == ("4.1",)
    with pytest.raises(TypeError):
        context.sections["4.1"] = original.sections["4.1"]
    with pytest.raises(FrozenInstanceError):
        context.query = "forged"


def test_render_context_rejects_mismatched_mapping_keys_and_unsafe_scalars():
    original = make_render_context()
    with pytest.raises(ValueError):
        replace(original, decisions={"4.0": original.decisions["4.1"], "4.1": original.decisions["4.1"]})
    with pytest.raises(ValueError):
        replace(original, query="unsafe\x00query")


def test_render_manifest_copies_sequences_and_allows_repeated_asset_ids():
    charts = ["D1", "D1"]
    manifest = RenderManifest(
        section_ids=["4.1"],
        source_refs=["I1"],
        table_dataset_ids=[],
        chart_dataset_ids=charts,
        applicable_required_section_ids=["4.1"],
        renderer_version="1",
    )

    charts.clear()

    assert manifest.chart_dataset_ids == ("D1", "D1")
    with pytest.raises(FrozenInstanceError):
        manifest.renderer_version = "2"
    with pytest.raises(ValueError):
        replace(manifest, source_refs=("not-a-source",))


def test_optional_applicable_section_may_be_omitted():
    context = make_render_context()
    optional = replace(context.outline.section("4.1"), required_when_applicable=False)
    outline = ReportOutline(
        context.outline.template_id,
        context.outline.template_name,
        context.outline.version,
        (context.outline.section("4.0"), optional),
    )
    context = replace(context, outline=outline, sections={})

    html_text, manifest = HTMLReportRenderer("1").render(context)

    assert manifest.section_ids == ()
    assert manifest.applicable_required_section_ids == ()
    assert not BeautifulSoup(html_text, "lxml").select("section[data-section-id]")


def test_system_required_section_cannot_be_omitted_even_when_outline_flag_is_false():
    context = make_render_context()
    optional = replace(context.outline.section("4.1"), required_when_applicable=False)
    outline = ReportOutline(
        context.outline.template_id,
        context.outline.template_name,
        context.outline.version,
        (context.outline.section("4.0"), optional),
    )
    decisions = dict(context.decisions)
    decisions["4.1"] = SectionDecision("4.1", Applicability.SYSTEM_REQUIRED, "required", ())

    with pytest.raises(ReportEngineError):
        HTMLReportRenderer("1").render(
            replace(context, outline=outline, decisions=decisions, sections={})
        )


def test_renderer_rejects_present_non_applicable_section():
    context = make_render_context()
    decisions = dict(context.decisions)
    decisions["4.1"] = SectionDecision("4.1", Applicability.NOT_APPLICABLE, "omitted", ())

    with pytest.raises(ReportEngineError):
        HTMLReportRenderer("1").render(replace(context, decisions=decisions))


def test_renderer_uses_deterministic_heading_hierarchy():
    context = make_render_context()
    source_ref = context.sections["4.1"].blocks[0].source_refs[0]
    parent = context.outline.section("4.0")
    decisions = dict(context.decisions)
    decisions["4.0"] = SectionDecision(
        "4.0", Applicability.APPLICABLE, "matching evidence", (source_ref,)
    )
    sections = dict(context.sections)
    sections["4.0"] = SectionGenerationResult(
        "4.0",
        parent.title,
        (ContentBlock("fact", "反馈概览事实。", (source_ref,)),),
        (),
        (),
    )

    html_text, _manifest = HTMLReportRenderer("1").render(
        replace(context, decisions=decisions, sections=sections)
    )
    soup = BeautifulSoup(html_text, "lxml")

    assert soup.select_one('section[data-section-id="4.0"] > h2')
    assert soup.select_one('section[data-section-id="4.1"] > h3')


def test_duplicate_dataset_chart_requests_are_rendered_in_request_order():
    context = make_render_context()
    result = context.sections["4.1"]
    result = replace(
        result,
        chart_requests=(
            ChartRequest("D1", "pie", "第一张图"),
            ChartRequest("D1", "pie", "第二张图"),
        ),
    )
    context = replace(context, sections={"4.1": result})

    html_text, manifest = HTMLReportRenderer("1").render(context)
    charts = BeautifulSoup(html_text, "lxml").select("svg.report-chart")

    assert manifest.chart_dataset_ids == ("D1", "D1")
    assert [chart.title.get_text() for chart in charts] == ["第一张图", "第二张图"]
