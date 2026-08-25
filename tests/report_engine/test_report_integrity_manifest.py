import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.renderers.html_renderer import HTMLReportRenderer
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
