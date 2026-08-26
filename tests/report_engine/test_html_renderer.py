from dataclasses import FrozenInstanceError, replace

import pytest
from bs4 import BeautifulSoup

from ReportEngine.errors import ReportEngineError
from ReportEngine.renderers import html_renderer
from ReportEngine.renderers.chart_renderer import ChartRenderer
from ReportEngine.renderers.html_renderer import (
    HTMLReportRenderer,
    RenderManifest,
    ReportRenderContext,
)
from ReportEngine.report_outline import Applicability, OutlineSection, ReportOutline, SectionDecision
from ReportEngine.section_contracts import ChartRequest, ContentBlock, SectionGenerationResult
from tests.report_engine.render_fixtures import make_render_context


def _with_parent_fact(context, text="反馈概览事实。"):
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
        (ContentBlock("fact", text, (source_ref,)),),
        (),
        (),
    )
    return replace(context, decisions=decisions, sections=sections)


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


def test_optional_applicable_section_may_be_omitted_when_another_fact_is_rendered():
    context = _with_parent_fact(make_render_context())
    optional = replace(context.outline.section("4.1"), required_when_applicable=False)
    outline = ReportOutline(
        context.outline.template_id,
        context.outline.template_name,
        context.outline.version,
        (context.outline.section("4.0"), optional),
    )
    context = replace(context, outline=outline, sections={"4.0": context.sections["4.0"]})

    html_text, manifest = HTMLReportRenderer("1").render(context)

    assert manifest.section_ids == ("4.0",)
    assert manifest.applicable_required_section_ids == ()
    assert BeautifulSoup(html_text, "lxml").select_one('[data-section-id="4.0"]')


def test_renderer_rejects_report_without_a_sourced_fact():
    context = make_render_context()
    optional = replace(context.outline.section("4.1"), required_when_applicable=False)
    context = replace(
        context,
        outline=replace(
            context.outline,
            sections=(context.outline.section("4.0"), optional),
        ),
        sections={},
    )

    with pytest.raises(ReportEngineError) as raised:
        HTMLReportRenderer("1").render(context)

    assert raised.value.code == "HTML_ASSEMBLY_INVALID"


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


def test_render_context_rejects_decision_source_missing_from_catalog():
    context = make_render_context()
    decisions = dict(context.decisions)
    decisions["4.1"] = SectionDecision(
        "4.1", Applicability.APPLICABLE, "forged", ("I999",)
    )

    with pytest.raises(ValueError, match="decision source reference"):
        replace(context, decisions=decisions)


def test_renderer_revalidates_block_sources_against_applicable_decision():
    context = make_render_context()
    decisions = dict(context.decisions)
    decisions["4.1"] = SectionDecision(
        "4.1", Applicability.APPLICABLE, "different evidence", ("Q1",)
    )

    with pytest.raises(ReportEngineError) as raised:
        HTMLReportRenderer("1").render(replace(context, decisions=decisions))

    assert raised.value.code == "SECTION_SOURCE_UNSUPPORTED"


def test_renderer_revalidates_content_permissions():
    context = make_render_context()
    child = replace(
        context.outline.section("4.1"), allowed_content_types=("recommendation",)
    )
    outline = replace(
        context.outline,
        sections=(context.outline.section("4.0"), child),
    )

    with pytest.raises(ReportEngineError) as raised:
        HTMLReportRenderer("1").render(replace(context, outline=outline))

    assert raised.value.code == "SECTION_SCHEMA_INVALID"


def test_renderer_allows_distinct_same_dataset_charts_in_request_order():
    context = make_render_context()
    result = replace(
        context.sections["4.1"],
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


def test_renderer_rejects_dataset_not_bound_to_section_evidence():
    context = make_render_context()
    block_ref = context.sections["4.1"].blocks[0].source_refs[0]
    decisions = dict(context.decisions)
    decisions["4.1"] = SectionDecision(
        "4.1", Applicability.APPLICABLE, "text evidence only", (block_ref,)
    )

    with pytest.raises(ReportEngineError) as raised:
        HTMLReportRenderer("1").render(replace(context, decisions=decisions))

    assert raised.value.code == "CHART_DATA_UNVERIFIED"


def test_system_required_section_uses_validated_factual_citation_union():
    context = _with_parent_fact(make_render_context())
    decisions = dict(context.decisions)
    decisions["4.0"] = SectionDecision(
        "4.0", Applicability.SYSTEM_REQUIRED, "required summary", ()
    )

    html_text, manifest = HTMLReportRenderer("1").render(
        replace(context, decisions=decisions)
    )

    assert manifest.section_ids == ("4.0", "4.1")
    assert "反馈概览事实。" in html_text


def test_system_required_section_rejects_dataset_outside_factual_citation_union():
    context = _with_parent_fact(make_render_context())
    parent = replace(
        context.outline.section("4.0"), allowed_chart_types=("pie",)
    )
    outline = replace(
        context.outline,
        sections=(parent, context.outline.section("4.1")),
    )
    decisions = dict(context.decisions)
    decisions["4.0"] = SectionDecision(
        "4.0", Applicability.SYSTEM_REQUIRED, "required summary", ()
    )
    sections = dict(context.sections)
    sections["4.0"] = replace(
        sections["4.0"],
        chart_requests=(ChartRequest("D1", "pie", "摘要图"),),
    )

    with pytest.raises(ReportEngineError) as raised:
        HTMLReportRenderer("1").render(
            replace(
                context,
                outline=outline,
                decisions=decisions,
                sections=sections,
            )
        )

    assert raised.value.code == "CHART_DATA_UNVERIFIED"


def test_renderer_uses_deterministic_heading_hierarchy():
    context = _with_parent_fact(make_render_context())

    html_text, _manifest = HTMLReportRenderer("1").render(context)
    soup = BeautifulSoup(html_text, "lxml")

    assert soup.select_one('section[data-section-id="4.0"] > h2')
    assert soup.select_one('section[data-section-id="4.1"] > h3')


def test_same_dataset_chart_requests_across_sections_render_in_outline_order():
    context = _with_parent_fact(make_render_context())
    parent = replace(
        context.outline.section("4.0"), allowed_chart_types=("pie",)
    )
    outline = replace(
        context.outline,
        sections=(parent, context.outline.section("4.1")),
    )
    sections = dict(context.sections)
    sections["4.0"] = replace(
        sections["4.0"],
        chart_requests=(ChartRequest("D1", "pie", "第一张图"),),
    )
    sections["4.1"] = replace(
        sections["4.1"],
        chart_requests=(ChartRequest("D1", "pie", "第二张图"),),
    )
    decisions = dict(context.decisions)
    decisions["4.0"] = SectionDecision(
        "4.0",
        Applicability.APPLICABLE,
        "matching evidence",
        tuple(
            dict.fromkeys(
                (
                    *decisions["4.0"].source_refs,
                    *context.datasets.get("D1").source_refs,
                )
            )
        ),
    )
    context = replace(
        context,
        outline=outline,
        decisions=decisions,
        sections=sections,
    )

    html_text, manifest = HTMLReportRenderer("1").render(context)
    charts = BeautifulSoup(html_text, "lxml").select("svg.report-chart")

    assert manifest.chart_dataset_ids == ("D1", "D1")
    assert [chart.title.get_text() for chart in charts] == ["第一张图", "第二张图"]


def test_renderer_rejects_noncanonical_chart_renderer():
    context = make_render_context()

    class CustomChartRenderer(ChartRenderer):
        pass

    with pytest.raises(ValueError, match="exact ChartRenderer"):
        HTMLReportRenderer("1", CustomChartRenderer())
    with pytest.raises(ValueError, match="canonical configuration"):
        HTMLReportRenderer("1", ChartRenderer(palette=("#000000",)))


def test_render_resource_limit_constants_are_fixed():
    assert html_renderer.MAX_RENDER_SECTIONS == 256
    assert html_renderer.MAX_RENDER_BLOCKS == 4096
    assert html_renderer.MAX_RENDER_TEXT_CHARS == 2_000_000
    assert html_renderer.MAX_DATASET_ROWS == 5_000
    assert html_renderer.MAX_RENDER_CELLS == 100_000
    assert html_renderer.MAX_HTML_BYTES == 10 * 1024 * 1024


@pytest.mark.parametrize(
    ("limit_name", "limit_value", "message"),
    (
        ("MAX_RENDER_SECTIONS", 1, "section limit"),
        ("MAX_RENDER_BLOCKS", 0, "block limit"),
        ("MAX_RENDER_TEXT_CHARS", 10, "text limit"),
        ("MAX_DATASET_ROWS", 1, "row limit"),
        ("MAX_RENDER_CELLS", 3, "cell limit"),
    ),
)
def test_render_context_rejects_resource_limits(
    monkeypatch, limit_name, limit_value, message
):
    context = make_render_context()
    monkeypatch.setattr(html_renderer, limit_name, limit_value)

    with pytest.raises(ValueError, match=message):
        replace(context)


def test_renderer_rejects_final_html_over_byte_limit(monkeypatch):
    context = make_render_context()
    monkeypatch.setattr(html_renderer, "MAX_HTML_BYTES", 100)

    with pytest.raises(ReportEngineError, match="size limit") as raised:
        HTMLReportRenderer("1").render(context)

    assert raised.value.code == "HTML_ASSEMBLY_INVALID"
