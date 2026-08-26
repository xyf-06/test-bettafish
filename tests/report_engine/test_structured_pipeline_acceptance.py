from pathlib import Path

from ReportEngine.renderers.html_renderer import HTMLReportRenderer
from ReportEngine.validators.report_validator import ReportIntegrityValidator
from ReportEngine.writers.atomic_report_writer import AtomicReportWriter
from tests.report_engine.render_fixtures import make_render_context


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_production_tree_has_no_single_shot_html_generation_path():
    production = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (PROJECT_ROOT / "ReportEngine").rglob("*.py")
    )
    prohibited = (
        "HTMLGenerationNode",
        "SYSTEM_PROMPT_HTML_GENERATION",
        "input_schema_html_generation",
        "不少于3万字",
        "Chart.js",
        "new Chart",
        "cdn.jsdelivr",
        "<canvas",
        "def _generate_html_report",
        "def _save_report",
    )
    assert not [term for term in prohibited if term in production]
    assert not (PROJECT_ROOT / "ReportEngine/nodes/html_generation_node.py").exists()


def test_structured_report_round_trips_through_full_validation_and_atomic_write(tmp_path):
    context = make_render_context(with_dataset=True, with_table=True)
    renderer = HTMLReportRenderer("1")
    html_text, manifest = renderer.render(context)
    validator = ReportIntegrityValidator()

    validator.validate(html_text, context, manifest)
    destination = tmp_path / "accepted-report.html"
    digest = AtomicReportWriter(
        lambda candidate: validator.validate(candidate, context, manifest)
    ).publish(html_text, destination)

    assert destination.read_bytes() == html_text.encode("utf-8")
    assert len(digest) == 64
    assert manifest.applicable_required_section_ids == ("4.1",)
    assert manifest.table_dataset_ids == ("D1",)
    assert manifest.chart_dataset_ids == ("D1",)
    assert "<canvas" not in html_text
    assert html_text.count("http://") == 1
    assert 'xmlns="http://www.w3.org/2000/svg"' in html_text
    assert "https://" not in html_text


def test_report_without_verified_dataset_keeps_fact_and_omits_assets():
    context = make_render_context(with_dataset=False)
    html_text, manifest = HTMLReportRenderer("1").render(context)

    assert "样本中出现口味反馈" in html_text
    assert manifest.table_dataset_ids == ()
    assert manifest.chart_dataset_ids == ()
    assert '<svg class="report-chart"' not in html_text
