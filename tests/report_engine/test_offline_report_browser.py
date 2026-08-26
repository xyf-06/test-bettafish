from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from ReportEngine.renderers.html_renderer import HTMLReportRenderer
from ReportEngine.validators.report_validator import ReportIntegrityValidator
from tests.report_engine.render_fixtures import make_render_context


@pytest.mark.parametrize(
    "viewport",
    ({"width": 1440, "height": 900}, {"width": 390, "height": 844}),
)
def test_report_renders_offline_without_blank_or_overlapping_core_ui(tmp_path, viewport):
    context = make_render_context(with_dataset=True, with_table=True)
    html_text, manifest = HTMLReportRenderer("1").render(context)
    ReportIntegrityValidator().validate(html_text, context, manifest)
    report_path = tmp_path / "offline-report.html"
    report_path.write_bytes(html_text.encode("utf-8"))

    requests = []
    console_errors = []
    page_errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        browser_context = browser.new_context(viewport=viewport)
        browser_context.set_offline(True)
        page = browser_context.new_page()
        page.on("request", lambda request: requests.append(request.url))
        page.on(
            "console",
            lambda message: console_errors.append(message.text)
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.goto(report_path.resolve().as_uri(), wait_until="load")

        assert page.locator("main").is_visible()
        assert page.locator('section[data-section-id="4.1"]').is_visible()
        assert page.locator("figure.report-table table").is_visible()
        svg = page.locator("svg.report-chart")
        assert svg.count() == 1
        svg_box = svg.bounding_box()
        assert svg_box and svg_box["width"] > 0 and svg_box["height"] > 0
        assert svg.locator("path, rect, polyline, circle").count() > 0
        assert page.locator("canvas").count() == 0
        assert page.locator('a.source-ref[href="#source-I2"]').count() > 0
        assert page.locator("#source-I2").count() == 1

        theme_button = page.locator("#theme-toggle")
        assert theme_button.is_visible()
        theme_button.click()
        assert page.locator("body").get_attribute("data-theme") == "dark"
        assert page.locator("#print-report").is_visible()
        assert page.locator("#back-top").is_visible()

        assert page.evaluate(
            "document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"
        )
        assert page.evaluate(
            """() => {
                const ids = ['theme-toggle', 'print-report', 'back-top'];
                const boxes = ids.map(id => document.getElementById(id).getBoundingClientRect());
                return boxes.every((box, index) => boxes.every((other, otherIndex) =>
                    index === otherIndex || box.right <= other.left || other.right <= box.left ||
                    box.bottom <= other.top || other.bottom <= box.top));
            }"""
        )
        assert not console_errors
        assert not page_errors
        assert all(url.startswith("file:") or url.startswith("data:") for url in requests)

        browser_context.close()
        browser.close()
