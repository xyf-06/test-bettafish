import re
from pathlib import Path


TEMPLATE = (
    Path(__file__).resolve().parents[1] / "templates" / "index.html"
).read_text(encoding="utf-8")


def function_body(name):
    match = re.search(rf"function\s+{re.escape(name)}\s*\([^)]*\)\s*\{{", TEMPLATE)
    assert match, f"missing function {name}"
    remainder = TEMPLATE[match.end():]
    next_function = re.search(r"\n\s{8}function\s+", remainder)
    return remainder[: next_function.start()] if next_function else remainder


def test_template_defines_persistent_run_context_helpers():
    assert "let currentRunId" in TEMPLATE
    assert "let currentRunQuery" in TEMPLATE
    assert "function createRunId(" in TEMPLATE
    assert "crypto.randomUUID" in function_body("createRunId")
    assert "function readRunContext(" in TEMPLATE
    assert "new URLSearchParams(window.location.search)" in function_body("readRunContext")
    assert "function persistRunContext(" in TEMPLATE
    assert "history.replaceState" in function_body("persistRunContext")
    assert "function buildEngineUrl(" in TEMPLATE


def test_explicit_search_generates_one_run_id_and_sends_it_to_all_iframes():
    body = function_body("performSearch")
    assert body.count("createRunId()") == 1
    assert "currentRunId = createRunId()" in body
    assert "currentRunQuery = query" in body
    assert "persistRunContext(currentRunId, currentRunQuery)" in body
    assert "buildEngineUrl(app, ports[app], query, true, currentRunId)" in body
    assert "preloadedIframes[app].src = searchUrl" in body


def test_page_refresh_preloads_exact_run_without_auto_search():
    body = function_body("preloadIframes")
    assert "readRunContext()" in body
    assert "runContext.runId" in body
    assert "runContext.query" in body
    assert "buildEngineUrl(app, port, runContext.query, false, runContext.runId)" in body


def test_engine_url_contains_query_auto_search_and_run_id():
    body = function_body("buildEngineUrl")
    assert "searchParams.set('query', query)" in body
    assert "searchParams.set('auto_search', autoSearch ? 'true' : 'false')" in body
    assert "searchParams.set('run_id', runId)" in body


def test_switching_tabs_does_not_rewrite_iframe_source():
    body = function_body("switchToApp") + function_body("updateEmbeddedPage")
    assert ".src =" not in body
    assert "setAttribute('src'" not in body


def test_report_status_requests_are_bound_to_current_run_and_query():
    helper = function_body("buildReportStatusUrl")
    assert "params.set('run_id', runId)" in helper
    assert "params.set('query', query)" in helper
    assert "encodeURIComponent" not in helper

    for function_name in ("checkReportLockStatus", "loadReportInterface", "checkReportStatus"):
        body = function_body(function_name)
        assert "buildReportStatusUrl(currentRunId, currentRunQuery)" in body


def test_report_auto_generation_requires_exact_ready_run():
    body = function_body("checkReportLockStatus")
    assert "currentRunId && currentRunQuery" in body
    assert "data.run_status === 'ready'" in body
    assert "data.engines_ready" not in body


def test_report_generation_posts_current_run_id_and_query():
    body = function_body("generateReport")
    assert "run_id: currentRunId" in body
    assert "query: currentRunQuery" in body
    assert "if (!currentRunId || !currentRunQuery)" in body
