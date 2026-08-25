from bs4 import BeautifulSoup

from ReportEngine.renderers.html_renderer import HTMLReportRenderer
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
