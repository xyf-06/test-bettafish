from dataclasses import replace

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.renderers.html_renderer import HTMLReportRenderer
from ReportEngine.section_contracts import ChartRequest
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


def test_validator_accepts_optional_applicable_omission():
    context = make_render_context()
    optional = replace(context.outline.section("4.1"), required_when_applicable=False)
    context = replace(
        context,
        outline=replace(context.outline, sections=(context.outline.section("4.0"), optional)),
        sections={},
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


def test_validator_accepts_duplicate_same_dataset_chart_requests():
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

    ReportIntegrityValidator().validate(html_text, context, manifest)
