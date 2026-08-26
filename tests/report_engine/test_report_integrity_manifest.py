from dataclasses import replace
from types import SimpleNamespace

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.renderers import html_renderer
from ReportEngine.renderers.html_renderer import HTMLReportRenderer
from ReportEngine.report_outline import Applicability, SectionDecision
from ReportEngine.section_contracts import ChartRequest, ContentBlock, SectionGenerationResult
from ReportEngine.validators import report_validator
from ReportEngine.validators.report_validator import ReportIntegrityValidator
from tests.report_engine.render_fixtures import make_render_context


def valid_rendered_report():
    context = make_render_context()
    html_text, manifest = HTMLReportRenderer("1").render(context)
    return html_text, context, manifest


def test_manifest_rejects_missing_required_section():
    html_text, context, manifest = valid_rendered_report()
    broken = html_text.replace(' data-section-id="4.1"', "", 1)
    with pytest.raises(ReportEngineError) as exc_info:
        ReportIntegrityValidator().validate(broken, context, manifest)
    assert exc_info.value.code == "HTML_ASSEMBLY_INVALID"


def test_manifest_rejects_unknown_source_or_external_resource():
    html_text, context, manifest = valid_rendered_report()
    broken = html_text.replace("</body>", '<img src="https://example.test/a.png"></body>')
    with pytest.raises(ReportEngineError):
        ReportIntegrityValidator().validate(broken, context, manifest)


def test_validator_accepts_optional_applicable_omission_with_another_fact():
    context = make_render_context()
    source_ref = context.sections["4.1"].blocks[0].source_refs[0]
    optional = replace(context.outline.section("4.1"), required_when_applicable=False)
    decisions = dict(context.decisions)
    decisions["4.0"] = SectionDecision(
        "4.0", Applicability.APPLICABLE, "matching evidence", (source_ref,)
    )
    parent_result = SectionGenerationResult(
        "4.0",
        context.outline.section("4.0").title,
        (ContentBlock("fact", "另一条有依据的事实。", (source_ref,)),),
        (),
        (),
    )
    context = replace(
        context,
        outline=replace(context.outline, sections=(context.outline.section("4.0"), optional)),
        decisions=decisions,
        sections={"4.0": parent_result},
    )
    html_text, manifest = HTMLReportRenderer("1").render(context)

    ReportIntegrityValidator().validate(html_text, context, manifest)


@pytest.mark.parametrize(
    "forge",
    (
        lambda manifest: replace(manifest, applicable_required_section_ids=()),
        lambda manifest: replace(manifest, renderer_version="2"),
    ),
)
def test_validator_recomputes_required_sections_and_renderer_version(forge):
    html_text, context, manifest = valid_rendered_report()

    with pytest.raises(ReportEngineError):
        ReportIntegrityValidator().validate(html_text, context, forge(manifest))


@pytest.mark.parametrize(
    "mutate",
    (
        lambda html: html.replace("样本中出现口味反馈。", "伪造事实。", 1),
        lambda html: html.replace("4.1 情感态度分析", "4.1 伪造标题", 1),
        lambda html: html.replace('href="#source-I1"', 'href="#source-Q1"', 1),
        lambda html: html.replace("<title>渠道样本</title>", "<title>伪造图表</title>", 1),
    ),
)
def test_validator_rejects_forged_section_or_chart_content(mutate):
    html_text, context, manifest = valid_rendered_report()

    with pytest.raises(ReportEngineError):
        ReportIntegrityValidator().validate(mutate(html_text), context, manifest)


@pytest.mark.parametrize(
    "mutate",
    (
        lambda html: html.replace("<figcaption>渠道明细</figcaption>", "<figcaption>伪造表格</figcaption>", 1),
        lambda html: html.replace("<th>渠道</th>", "<th>伪造列</th>", 1),
        lambda html: html.replace("<td>微博</td>", "<td>伪造单元格</td>", 1),
    ),
)
def test_validator_rejects_forged_table_content(mutate):
    context = make_render_context(with_table=True)
    html_text, manifest = HTMLReportRenderer("1").render(context)

    with pytest.raises(ReportEngineError):
        ReportIntegrityValidator().validate(mutate(html_text), context, manifest)


def test_validator_rejects_context_with_dataset_outside_section_evidence():
    html_text, context, manifest = valid_rendered_report()
    block_ref = context.sections["4.1"].blocks[0].source_refs[0]
    decisions = dict(context.decisions)
    decisions["4.1"] = SectionDecision(
        "4.1", Applicability.APPLICABLE, "text evidence only", (block_ref,)
    )

    with pytest.raises(ReportEngineError) as raised:
        ReportIntegrityValidator().validate(
            html_text,
            replace(context, decisions=decisions),
            manifest,
        )

    assert raised.value.code == "HTML_ASSEMBLY_INVALID"


@pytest.mark.parametrize(
    "mutate",
    (
        lambda html: html.replace("<script>", "<script>void 0;</script><script>", 1),
        lambda html: html.replace("<script>", '<script nonce="forged">', 1),
        lambda html: html.replace("window.print()", "window.stop()", 1),
        lambda html: html.replace("<style>", "<style>body{display:none}</style><style>", 1),
    ),
)
def test_validator_rejects_extra_modified_or_attributed_fixed_assets(mutate):
    html_text, context, manifest = valid_rendered_report()

    with pytest.raises(ReportEngineError):
        ReportIntegrityValidator().validate(mutate(html_text), context, manifest)


def test_validator_accepts_distinct_same_dataset_charts_in_canonical_order():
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

    ReportIntegrityValidator().validate(html_text, context, manifest)

    assert manifest.chart_dataset_ids == ("D1", "D1")


def test_validator_rejects_duplicate_facts_after_whitespace_and_case_normalization():
    context = make_render_context(model_text="SAME fact")
    source_ref = context.sections["4.1"].blocks[0].source_refs[0]
    decisions = dict(context.decisions)
    decisions["4.0"] = SectionDecision(
        "4.0", Applicability.APPLICABLE, "matching evidence", (source_ref,)
    )
    parent_result = SectionGenerationResult(
        "4.0",
        context.outline.section("4.0").title,
        (ContentBlock("fact", "  same\tFACT  ", (source_ref,)),),
        (),
        (),
    )
    context = replace(
        context,
        decisions=decisions,
        sections={"4.0": parent_result, "4.1": context.sections["4.1"]},
    )
    html_text, manifest = HTMLReportRenderer("1").render(context)

    with pytest.raises(ReportEngineError, match="duplicate factual block"):
        ReportIntegrityValidator().validate(html_text, context, manifest)


def test_validator_accepts_matching_state_section_manifest():
    html_text, context, manifest = valid_rendered_report()
    state = SimpleNamespace(
        section_states={
            "4.0": SimpleNamespace(status="not_applicable"),
            "4.1": SimpleNamespace(status="validated"),
        }
    )

    ReportIntegrityValidator().validate(html_text, context, manifest, state=state)


@pytest.mark.parametrize(
    "section_states",
    (
        {"4.0": SimpleNamespace(status="not_applicable")},
        {
            "4.0": SimpleNamespace(status="validated"),
            "4.1": SimpleNamespace(status="validated"),
        },
    ),
)
def test_validator_rejects_malformed_or_mismatched_state_manifest(section_states):
    html_text, context, manifest = valid_rendered_report()

    with pytest.raises(ReportEngineError) as raised:
        ReportIntegrityValidator().validate(
            html_text,
            context,
            manifest,
            state=SimpleNamespace(section_states=section_states),
        )

    assert raised.value.code == "HTML_ASSEMBLY_INVALID"


def test_raw_validator_rejects_html_size_before_parser(monkeypatch):
    html_text = "<!DOCTYPE html><html><head></head><body>content</body></html>"
    monkeypatch.setattr(html_renderer, "MAX_HTML_BYTES", 20)

    def unexpected_parser(*_args, **_kwargs):
        raise AssertionError("parser must not run for oversized HTML")

    monkeypatch.setattr(report_validator, "BeautifulSoup", unexpected_parser)

    with pytest.raises(ReportEngineError, match="size limit") as raised:
        ReportIntegrityValidator.validate_raw_html(html_text)

    assert raised.value.code == "HTML_ASSEMBLY_INVALID"
