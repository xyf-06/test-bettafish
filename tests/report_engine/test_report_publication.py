import hashlib
from pathlib import Path

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.validators.report_validator import ReportIntegrityValidator
from ReportEngine.writers.atomic_report_writer import AtomicReportWriter


FIXTURES = Path(__file__).parent / "fixtures"


def complete_html(body="<p>Complete report</p>"):
    return "<!doctype html><html><head><title>Report</title></head><body>{}</body></html>".format(
        body
    )


def assert_invalid(html_text):
    with pytest.raises(ReportEngineError) as raised:
        ReportIntegrityValidator.validate_raw_html(html_text)
    assert raised.value.code == "HTML_ASSEMBLY_INVALID"
    assert raised.value.retryable is False


@pytest.mark.parametrize("html_text", (None, "", "   \n\t"))
def test_non_string_or_empty_html_is_rejected(html_text):
    assert_invalid(html_text)


def test_observed_truncated_fixture_remains_a_rejected_eight_canvas_response():
    html_text = (FIXTURES / "truncated_mcdonald_report.html").read_text(encoding="utf-8")

    assert html_text.count("<canvas") == 8
    assert "</body>" not in html_text.lower()
    assert "</html>" not in html_text.lower()
    assert "new Chart(" not in html_text
    assert html_text.rstrip().endswith("<h3>7.3 产品与服务")
    assert_invalid(html_text)


@pytest.mark.parametrize(
    "html_text",
    (
        "<html><head></head><body>report</body></html>",
        "<!doctype html><html><head><body>report</body></html>",
        "<!doctype html><html><head></head><main>report</main></html>",
        "<!doctype html><html><head></head><body>report</html>",
        "<!doctype html><html><head></head><body>report</body>",
        complete_html() + " trailing garbage",
    ),
)
def test_required_raw_boundaries_are_rejected_before_parser_repair(html_text):
    assert_invalid(html_text)


@pytest.mark.parametrize(
    "html_text",
    (
        "```html\n" + complete_html(),
        complete_html("<p>{event_time}</p>"),
        complete_html("<canvas></canvas>"),
        complete_html('<script src=" HTTPS://cdn.example/chart.js "></script>'),
        complete_html('<img src=" //cdn.example/image.png ">'),
        complete_html('<link href="http://cdn.example/style.css" rel="stylesheet">'),
        complete_html('<button onClick="run()">Run</button>'),
    ),
)
def test_unsafe_or_unresolved_html_is_rejected(html_text):
    assert_invalid(html_text)


def test_embedded_css_braces_and_fixed_inline_script_are_allowed():
    html_text = complete_html(
        "<style>.chart { color: red; }</style>"
        "<script>const chartReady = true;</script><svg aria-label='chart'></svg>"
    )

    ReportIntegrityValidator.validate_raw_html(html_text)


def test_valid_complete_html_publishes_and_returns_utf8_digest(tmp_path):
    html_text = complete_html("<p>报告：完成</p>")
    destination = tmp_path / "reports" / "report.html"

    digest = AtomicReportWriter(ReportIntegrityValidator.validate_raw_html).publish(
        html_text, destination
    )

    assert digest == hashlib.sha256(html_text.encode("utf-8")).hexdigest()
    assert destination.read_text(encoding="utf-8") == html_text


def test_publish_validates_before_write_and_again_after_reread(tmp_path):
    calls = []

    def validate(html_text):
        calls.append(html_text)

    html_text = complete_html()
    AtomicReportWriter(validate).publish(html_text, tmp_path / "report.html")

    assert calls == [html_text, html_text]


def test_validation_failure_before_write_creates_no_temp_or_formal_file(tmp_path):
    destination = tmp_path / "report.html"

    with pytest.raises(ReportEngineError):
        AtomicReportWriter(ReportIntegrityValidator.validate_raw_html).publish(
            "incomplete", destination
        )

    assert not destination.exists()
    assert list(tmp_path.glob(".report.html.*.tmp")) == []


def test_second_validation_failure_preserves_existing_file_and_cleans_temp(tmp_path):
    destination = tmp_path / "report.html"
    destination.write_text("existing report", encoding="utf-8")
    calls = 0

    def validate(html_text):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ReportEngineError("HTML_ASSEMBLY_INVALID", "reread rejected")

    with pytest.raises(ReportEngineError):
        AtomicReportWriter(validate).publish(complete_html(), destination)

    assert destination.read_text(encoding="utf-8") == "existing report"
    assert list(tmp_path.glob(".report.html.*.tmp")) == []


def test_replace_failure_preserves_existing_file_and_cleans_temp(tmp_path, monkeypatch):
    destination = tmp_path / "report.html"
    destination.write_text("existing report", encoding="utf-8")

    def fail_replace(source, target):
        raise OSError("replace failed")

    monkeypatch.setattr(
        "ReportEngine.writers.atomic_report_writer.os.replace", fail_replace
    )

    with pytest.raises(OSError, match="replace failed"):
        AtomicReportWriter(ReportIntegrityValidator.validate_raw_html).publish(
            complete_html(), destination
        )

    assert destination.read_text(encoding="utf-8") == "existing report"
    assert list(tmp_path.glob(".report.html.*.tmp")) == []


def test_written_unicode_round_trips_exactly(tmp_path):
    html_text = complete_html("<p>你好，世界。Café.</p>")
    destination = tmp_path / "unicode.html"

    AtomicReportWriter(ReportIntegrityValidator.validate_raw_html).publish(
        html_text, destination
    )

    assert destination.read_bytes() == html_text.encode("utf-8")


def test_multiline_lf_unicode_html_publishes_exact_bytes_and_digest(tmp_path):
    html_text = (
        "<!doctype html>\n"
        "<html>\n"
        "<head><title>报告</title></head>\n"
        "<body><p>你好，世界。</p></body>\n"
        "</html>\n"
    )
    destination = tmp_path / "multiline.html"

    digest = AtomicReportWriter(ReportIntegrityValidator.validate_raw_html).publish(
        html_text, destination
    )
    published_bytes = destination.read_bytes()

    assert published_bytes == html_text.encode("utf-8")
    assert hashlib.sha256(published_bytes).hexdigest() == digest
