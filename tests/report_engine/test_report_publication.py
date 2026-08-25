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
        "<!doctype html><head></head><body>report</body></html>",
        "<!doctype html><html><title>Report</title></head><body>report</body></html>",
        "<!doctype html><html><html><head></head><body>report</body></html>",
        "<!doctype html><html><head><head></head><body>report</body></html>",
        "<!doctype html><html><head></head><body><body>report</body></html>",
        "<!doctype html><!doctype html><html><head></head><body>report</body></html>",
        "<!doctype html><html><body>report</body><head></head></html>",
        "<!doctype html><html><head><body>report</body></head></html>",
    ),
)
def test_raw_document_skeleton_requires_unique_ordered_boundary_tags(html_text):
    assert_invalid(html_text)


@pytest.mark.parametrize(
    "html_text",
    (
        "<!doctype html><html><script>'<head></head>'</script><body>x</body></html>",
        "<!doctype html><html><!-- <head></head> --><body>x</body></html>",
        "<!doctype html><html/><head></head><body>x</body></html>",
        "<!doctype html><html><head/><body>x</body></html>",
        "<!doctype html><html><head></head><body/>x</html>",
    ),
)
def test_lexical_boundary_validation_ignores_fake_tags_and_rejects_self_closing(html_text):
    assert_invalid(html_text)


def test_fixed_script_string_with_boundary_like_text_is_allowed():
    ReportIntegrityValidator.validate_raw_html(
        "<!doctype html><html><head><script>const markup = '<body>';</script>"
        "</head><body>x</body></html>"
    )


@pytest.mark.parametrize(
    "raw_text_tag",
    ("title", "textarea", "xmp", "iframe", "noembed", "noframes"),
)
def test_raw_text_elements_cannot_supply_missing_real_body(raw_text_tag):
    assert_invalid(
        "<!doctype html><html><head></head><{0}><body></body></{0}></html>".format(
            raw_text_tag
        )
    )


def test_plaintext_cannot_supply_missing_real_body():
    assert_invalid(
        "<!doctype html><html><head></head><plaintext><body></body></plaintext></html>"
    )


def test_real_body_after_raw_text_element_is_allowed():
    ReportIntegrityValidator.validate_raw_html(
        "<!doctype html><html><head><textarea><body></textarea></head>"
        "<body>report</body></html>"
    )


@pytest.mark.parametrize(
    "body",
    (
        "<textarea/><body></body></textarea>",
        "<noscript><body></body></noscript>",
        "<template><body></body></template>",
        "<div><body></body></div>",
    ),
)
def test_document_context_rejects_nested_or_self_closing_body_spoofs(body):
    assert_invalid("<!doctype html><html><head></head>" + body + "</html>")


def test_strict_document_context_allows_normal_html_and_foreign_svg_shapes():
    ReportIntegrityValidator.validate_raw_html(
        "<!doctype html><html><head><meta charset='utf-8'><style>.chart { fill: red; }"
        "</style><script>const ready = true;</script></head><body><main><section>"
        "<p>report</p><img src='data:image/png;base64,iVBORw0KGgo='><svg viewBox='0 0 1 1'>"
        "<path d='M0 0'/><rect width='1' height='1'/><circle r='1'/></svg>"
        "</section></main></body></html>"
    )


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


@pytest.mark.parametrize(
    "body",
    (
        '<iframe src=" HTTPS://cdn.example/embed "></iframe>',
        '<video src="//cdn.example/video.mp4"></video>',
        '<audio src="https://cdn.example/audio.mp3"></audio>',
        '<source src="https://cdn.example/source.mp4">',
        '<img srcset=" HTTPS://cdn.example/image.png 1x">',
        '<object data="https://cdn.example/object"></object>',
        '<embed src="https://cdn.example/embed">',
        '<form action="https://cdn.example/submit"></form>',
        '<button formaction="https://cdn.example/submit">Submit</button>',
        '<svg><image href="https://cdn.example/image.svg"></image></svg>',
        '<svg><use xlink:href="//cdn.example/sprite.svg#icon"></use></svg>',
        '<p style="background-image: url( HTTPS://cdn.example/image.png )">x</p>',
        '<style>@import url("https://cdn.example/style.css");</style>',
        '<style>.hero { background: url(//cdn.example/image.png); }</style>',
        '<a href=" javascript:alert(1)">unsafe</a>',
        '<a href="data:text/html,unsafe">unsafe data navigation</a>',
        '<input src="https://cdn.example/input.png">',
        '<track src="https://cdn.example/captions.vtt">',
        '<object codebase="https://cdn.example/"></object>',
        '<iframe srcdoc="<script>window.alert(1)</script>"></iframe>',
        '<svg><rect fill="url(https://cdn.example/fill.svg)"></rect></svg>',
        '<svg><rect filter="url(//cdn.example/filter.svg)"></rect></svg>',
        '<svg><script href="https://cdn.example/script.js"></script></svg>',
        '<svg><script xlink:href="https://cdn.example/script.js"></script></svg>',
        '<svg><feImage href="https://cdn.example/image.png"></feImage></svg>',
        '<svg><feImage xlink:href="//cdn.example/image.png"></feImage></svg>',
    ),
)
def test_resource_bearing_urls_are_rejected_everywhere(body):
    assert_invalid(complete_html(body))


def test_internal_fragment_references_are_allowed():
    ReportIntegrityValidator.validate_raw_html(
        complete_html('<a href="#details">Details</a><svg><use href="#mark"></use></svg>')
    )


def test_navigation_anchors_and_safe_data_images_are_allowed():
    ReportIntegrityValidator.validate_raw_html(
        complete_html(
            '<a href="https://source.example/report">Source</a>'
            '<a href="mailto:editor@example.com">Contact</a>'
            '<a href="#details">Details</a>'
            '<img src="data:image/png;base64,iVBORw0KGgo=">'
        )
    )


def test_svg_internal_fragments_and_safe_raster_data_images_are_allowed():
    ReportIntegrityValidator.validate_raw_html(
        complete_html(
            '<svg><use href="#symbol"></use><feImage href="#image"></feImage>'
            '<feImage href="data:image/png;base64,iVBORw0KGgo="></feImage></svg>'
        )
    )


def test_svg_navigation_anchors_allow_sources_and_fragments():
    ReportIntegrityValidator.validate_raw_html(
        complete_html(
            '<svg><a href="https://source.example/report"><text>Source</text></a>'
            '<a xlink:href="#details"><text>Details</text></a></svg>'
        )
    )


@pytest.mark.parametrize(
    "href",
    (
        "java\nscript:alert(1)",
        "java\tscript:alert(1)",
        "java&#x0A;script:alert(1)",
        "ftp://source.example/report",
        "/relative-report.html",
    ),
)
def test_navigation_urls_reject_control_character_schemes_and_unsafe_schemes(href):
    assert_invalid(complete_html('<a href="' + href + '">unsafe</a>'))


def test_single_safe_data_image_srcset_candidate_with_descriptor_is_allowed():
    ReportIntegrityValidator.validate_raw_html(
        complete_html('<img srcset="data:image/png;base64,iVBORw0KGgo= 1x">')
    )


@pytest.mark.parametrize(
    "body",
    (
        "<script>const payload = {foo};</script>",
        "<p>Set notation {foo} remains literal prose.</p>",
    ),
)
def test_non_legacy_single_brace_content_is_allowed(body):
    ReportIntegrityValidator.validate_raw_html(complete_html(body))


def test_known_legacy_and_template_placeholders_are_rejected():
    legacy_placeholders = (
        "event_time",
        "event_nature",
        "event_scope",
        "sentiment_analysis",
        "opinion_distribution",
        "media_analysis",
        "report_focus",
        "direct_impact",
        "potential_impact",
        "immediate_actions",
        "long_term_strategy",
        "conclusion",
        "generation_time",
    )

    for placeholder in legacy_placeholders:
        assert_invalid(complete_html("<p>{" + placeholder + "}</p>"))
    assert_invalid(complete_html("<p>{{ name }}</p>"))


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


def test_changed_staged_bytes_fail_before_replace_and_validate_reread(tmp_path, monkeypatch):
    destination = tmp_path / "report.html"
    destination.write_text("existing report", encoding="utf-8")
    original_html = complete_html("<p>original</p>")
    staged_html = complete_html("<p>staged</p>")
    calls = []

    def validate(html_text):
        calls.append(html_text)

    monkeypatch.setattr(Path, "read_bytes", lambda path: staged_html.encode("utf-8"))

    with pytest.raises(ReportEngineError) as raised:
        AtomicReportWriter(validate).publish(original_html, destination)

    assert raised.value.code == "HTML_ASSEMBLY_INVALID"
    assert calls == [original_html, staged_html]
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
