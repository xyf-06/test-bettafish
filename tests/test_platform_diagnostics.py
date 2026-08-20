import asyncio
import importlib
import json
import logging
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest


MEDIA_CRAWLER_ROOT = (
    Path(__file__).parents[1]
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
)
if str(MEDIA_CRAWLER_ROOT) not in sys.path:
    sys.path.insert(0, str(MEDIA_CRAWLER_ROOT))

from tools import response_diagnostics


classify_api_browser_results = response_diagnostics.classify_api_browser_results
summarize_response = response_diagnostics.summarize_response


def test_response_summary_contains_shape_only_and_redacts_values():
    summary = summarize_response(
        200,
        {"data": [{"aweme_id": "secret-content"}], "extra": {"logid": "secret-token"}},
    )

    assert summary == {
        "http_status": 200,
        "top_level_keys": ["data", "extra"],
        "field_types": {"data": "list", "extra": "dict"},
        "collection_counts": {"data": 1},
    }
    assert "secret" not in repr(summary)


def test_douyin_request_logs_only_response_shape(monkeypatch, caplog):
    module = importlib.import_module("media_platform.douyin.client")

    class Response:
        status_code = 200
        text = '{"data":[{"aweme_id":"secret-content"}],"extra":{"logid":"secret-token"},"status_code":0,"has_more":0,"search_nil_info":{"reason":"secret-note"}}'

        def json(self):
            return {
                "data": [{"aweme_id": "secret-content"}],
                "extra": {"logid": "secret-token"},
                "status_code": 0,
                "has_more": 0,
                "search_nil_info": {"reason": "secret-note"},
            }

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, *args, **kwargs):
            return Response()

    client = object.__new__(module.DouYinClient)
    client.proxy = None
    client.timeout = 1
    monkeypatch.setattr(module.httpx, "AsyncClient", Client)

    with caplog.at_level(logging.INFO, logger="MediaCrawler"):
        result = asyncio.run(client.request("GET", "https://example.invalid"))

    assert result["data"]
    assert "http_status" in caplog.text
    assert "collection_counts" in caplog.text
    assert "business_summary" in caplog.text
    assert "status_code" in caplog.text
    assert "secret-content" not in caplog.text
    assert "secret-token" not in caplog.text


@pytest.mark.parametrize(
    ("api_items", "browser_items", "expected"),
    [
        ([], [], "PLATFORM_BUSINESS_EMPTY"),
        ([], [{"id": "browser-only"}], "PLATFORM_API_SOFT_BLOCK"),
        ([{"id": "api-only"}], [], "PLATFORM_SCHEMA_CHANGED"),
    ],
)
def test_cross_check_classification_keeps_api_and_browser_semantics(
    api_items, browser_items, expected
):
    result = classify_api_browser_results(api_items, browser_items)
    assert result.response_class == expected
    assert result.api_count == len(api_items)
    assert result.browser_count == len(browser_items)


@pytest.mark.parametrize(
    ("browser_items", "expected"),
    [
        ([], "PLATFORM_BUSINESS_EMPTY"),
        ([{"id": "browser-only"}], "PLATFORM_API_SOFT_BLOCK"),
    ],
)
def test_bounded_browser_cross_check_calls_probe_once_and_classifies_empty_api(
    browser_items, expected
):
    calls = 0

    async def browser_probe():
        nonlocal calls
        calls += 1
        return browser_items

    result = asyncio.run(
        response_diagnostics.run_bounded_browser_cross_check(
            [], browser_probe, timeout_sec=0.1
        )
    )

    assert calls == 1
    assert result.response_class == expected
    assert result.api_count == 0
    assert result.browser_count == len(browser_items)


def test_bounded_browser_cross_check_timeout_is_a_stable_network_error():
    cancelled = False

    async def browser_probe():
        nonlocal cancelled
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled = True
            raise

    result = asyncio.run(
        response_diagnostics.run_bounded_browser_cross_check(
            [], browser_probe, timeout_sec=0.01
        )
    )

    assert result.response_class == "PLATFORM_NETWORK_ERROR"
    assert result.api_count == 0
    assert result.browser_count == 0
    assert cancelled is True


def test_bounded_browser_cross_check_serializes_concurrent_probes_globally():
    active = 0
    maximum_active = 0

    async def browser_probe():
        nonlocal active, maximum_active
        active += 1
        maximum_active = max(maximum_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return []

    async def run_both():
        return await asyncio.gather(
            response_diagnostics.run_bounded_browser_cross_check(
                [], browser_probe, timeout_sec=0.2
            ),
            response_diagnostics.run_bounded_browser_cross_check(
                [], browser_probe, timeout_sec=0.2
            ),
        )

    results = asyncio.run(run_both())

    assert maximum_active == 1
    assert [result.response_class for result in results] == [
        "PLATFORM_BUSINESS_EMPTY",
        "PLATFORM_BUSINESS_EMPTY",
    ]


def test_douyin_parser_accepts_only_known_aweme_shapes():
    module = importlib.import_module("media_platform.douyin.client")

    assert module.parse_douyin_search_response(
        {"data": [{"aweme_info": {"aweme_id": "1"}}], "extra": {"logid": "x"}}
    ) == [{"aweme_id": "1"}]

    with pytest.raises(module.ResponseSchemaChanged):
        module.parse_douyin_search_response({"unexpected": []})


def test_douyin_search_uses_current_web_search_parameter_shape():
    module = importlib.import_module("media_platform.douyin.client")

    captured = {}

    class Client(module.DouYinClient):
        async def get(self, uri, params=None, headers=None):
            captured["uri"] = uri
            captured["params"] = dict(params)
            captured["headers"] = dict(headers)
            return {"data": []}

    client = object.__new__(Client)
    client.headers = {"User-Agent": "test-agent"}

    asyncio.run(client.search_info_by_keyword("小米汽车", offset=10))

    assert captured["uri"] == "/aweme/v1/web/general/search/single/"
    assert captured["params"]["search_source"] == "normal_search"
    assert captured["params"]["from_group_id"] == ""
    assert captured["params"]["disable_rs"] == "0"
    assert captured["params"]["count"] == "10"
    assert captured["params"]["need_filter_settings"] == "0"
    assert captured["params"]["list_type"] == "single"
    assert captured["params"]["pc_search_top_1_params"] == (
        '{"enable_ai_search_top_1":1}'
    )
    # The normal-search context marker may be present but must never reuse a
    # captured source group id from another page/session/platform.
    assert "7378810571505847586" not in captured["params"].values()


def test_douyin_browser_probe_counts_current_result_cards():
    module = importlib.import_module("media_platform.douyin.core")

    class Locator:
        def __init__(self, selector):
            self.selector = selector

        async def count(self):
            assert "[data-e2e='alink-item']" in self.selector
            return 7

    class Page:
        waited_selector = None

        async def goto(self, url, wait_until, timeout=None):
            self.url = url
            self.wait_until = wait_until
            self.timeout = timeout

        async def wait_for_selector(self, selector, timeout):
            self.waited_selector = selector
            self.wait_timeout = timeout

        async def title(self):
            return "Douyin Search"

        def locator(self, selector):
            return Locator(selector)

    crawler = object.__new__(module.DouYinCrawler)
    crawler.context_page = Page()

    result = asyncio.run(crawler._browser_search_items("小米汽车"))

    assert len(result) == 2
    assert crawler.context_page.url.endswith("?type=general")
    assert crawler.context_page.wait_until == "domcontentloaded"
    assert crawler.context_page.timeout == 10000
    assert "[data-e2e='alink-item']" in crawler.context_page.waited_selector
    assert crawler.context_page.wait_timeout == 10000


def test_douyin_empty_api_cross_check_budget_covers_browser_probe_waits(monkeypatch):
    module = importlib.import_module("media_platform.douyin.core")
    crawler = object.__new__(module.DouYinCrawler)
    crawler._browser_search_items = AsyncMock(return_value=[])

    captured = {}

    async def fake_cross_check(api_items, browser_probe, timeout_sec):
        captured["timeout_sec"] = timeout_sec
        await browser_probe()
        return response_diagnostics.CrossCheckResult(
            "PLATFORM_BUSINESS_EMPTY",
            0,
            0,
        )

    monkeypatch.setattr(module, "run_bounded_browser_cross_check", fake_cross_check)

    asyncio.run(crawler.classify_empty_api_search("小米汽车"))

    assert captured["timeout_sec"] >= 20.0


def test_douyin_common_params_follow_browser_session(monkeypatch):
    module = importlib.import_module("media_platform.douyin.client")

    async def fake_sign(uri, query_string, post_data, user_agent, page):
        assert "msToken=None" not in query_string
        assert "browser_platform=Win32" in query_string
        assert "webid=7673360023942104595" in query_string
        return "signed"

    monkeypatch.setattr(module, "get_a_bogus", fake_sign)

    class Page:
        async def evaluate(self, script):
            if "window.localStorage" in script:
                return {
                    "__tea_cache_tokens_3722": json.dumps(
                            {
                                "web_id": "unused-web-id",
                                "user_unique_id": "7673360023942104595",
                            }
                        )
                }
            if "navigator" in script:
                return {
                    "browser_language": "zh-CN",
                    "browser_platform": "Win32",
                    "browser_name": "Chrome",
                    "browser_version": "151.0.0.0",
                    "browser_online": "true",
                    "engine_name": "Blink",
                    "engine_version": "151.0.0.0",
                    "os_name": "Windows",
                    "os_version": "10",
                    "cpu_core_num": "16",
                    "device_memory": "16",
                    "screen_width": "1365",
                    "screen_height": "900",
                    "downlink": "1.75",
                    "effective_type": "4g",
                    "round_trip_time": "200",
                }
            raise AssertionError(script)

    client = object.__new__(module.DouYinClient)
    client.headers = {"User-Agent": "test-agent"}
    client.playwright_page = Page()
    client.cookie_dict = {
        "UIFID": "uifid-cookie",
        "s_v_web_id": "verify-cookie",
    }
    params = {"keyword": "小米汽车"}

    asyncio.run(
        client._DouYinClient__process_req_params(
            "/aweme/v1/web/general/search/single/", params, client.headers
        )
    )

    assert params["webid"] == "7673360023942104595"
    assert params["uifid"] == "uifid-cookie"
    assert params["verifyFp"] == "verify-cookie"
    assert params["fp"] == "verify-cookie"
    assert params["browser_platform"] == "Win32"
    assert params["browser_version"] == "151.0.0.0"
    assert params["screen_width"] == "1365"
    assert params["screen_height"] == "900"
    assert "msToken" not in params
    assert params["a_bogus"] == "signed"


@pytest.mark.parametrize(
    ("module_name", "crawler_name", "client_name", "result_payload"),
    [
        ("media_platform.weibo.core", "WeiboCrawler", "wb_client", {"cards": []}),
        ("media_platform.douyin.core", "DouYinCrawler", "dy_client", {"data": []}),
    ],
)
def test_platform_core_cross_checks_an_empty_api_result_once(
    monkeypatch, module_name, crawler_name, client_name, result_payload
):
    module = importlib.import_module(module_name)
    crawler = object.__new__(getattr(module, crawler_name))
    client = AsyncMock()
    if client_name == "wb_client":
        client.get_note_by_keyword.return_value = result_payload
    else:
        client.search_info_by_keyword.return_value = result_payload
    setattr(crawler, client_name, client)
    crawler._browser_search_items = AsyncMock(return_value=[])
    crawler.batch_get_notes_comments = AsyncMock()
    crawler.batch_get_note_comments = AsyncMock()

    monkeypatch.setattr(module.config, "KEYWORDS", "test")
    monkeypatch.setattr(module.config, "START_PAGE", 1)
    monkeypatch.setattr(module.config, "CRAWLER_MAX_NOTES_COUNT", 1)
    monkeypatch.setattr(module.config, "CRAWLER_MAX_SLEEP_SEC", 0)
    if module_name.endswith("weibo.core"):
        monkeypatch.setattr(module.config, "WEIBO_SEARCH_TYPE", "default")
    else:
        monkeypatch.setattr(module.config, "PUBLISH_TIME_TYPE", 0)

    asyncio.run(crawler.search())

    crawler._browser_search_items.assert_awaited_once_with("test")
    assert crawler.last_response_class == "PLATFORM_BUSINESS_EMPTY"


@pytest.mark.parametrize(
    ("module_name", "crawler_name"),
    [
        ("media_platform.weibo.core", "WeiboCrawler"),
        ("media_platform.douyin.core", "DouYinCrawler"),
    ],
)
def test_platform_core_surfaces_browser_api_disagreement(module_name, crawler_name):
    module = importlib.import_module(module_name)
    crawler = object.__new__(getattr(module, crawler_name))
    crawler._browser_search_items = AsyncMock(return_value=[object()])

    with pytest.raises(module.PlatformResponseError) as exc_info:
        asyncio.run(crawler.classify_empty_api_search("test"))

    assert exc_info.value.response_class == "PLATFORM_API_SOFT_BLOCK"
    assert crawler.last_response_class == "PLATFORM_API_SOFT_BLOCK"


@pytest.mark.parametrize(
    ("module_name", "crawler_name", "client_name", "nonempty", "empty"),
    [
        (
            "media_platform.weibo.core",
            "WeiboCrawler",
            "wb_client",
            {"cards": [{"card_type": 9, "mblog": {"id": "wb-1"}}]},
            {"cards": []},
        ),
        (
            "media_platform.douyin.core",
            "DouYinCrawler",
            "dy_client",
            {"data": [{"aweme_info": {"aweme_id": "dy-1"}}], "extra": {}},
            {"data": []},
        ),
    ],
)
@pytest.mark.parametrize(
    ("keywords", "maximum"),
    [("first", 2), ("first,second", 1)],
    ids=("later-page-empty", "later-keyword-empty"),
)
def test_platform_run_with_any_saved_item_is_not_reclassified_empty(
    monkeypatch,
    module_name,
    crawler_name,
    client_name,
    nonempty,
    empty,
    keywords,
    maximum,
):
    module = importlib.import_module(module_name)
    structured_entry = importlib.import_module("structured_entry")
    crawler = object.__new__(getattr(module, crawler_name))
    client = AsyncMock()
    if client_name == "wb_client":
        client.get_note_by_keyword.side_effect = [nonempty, empty]
        monkeypatch.setattr(module.weibo_store, "update_weibo_note", AsyncMock())
        crawler.get_note_images = AsyncMock()
        crawler.batch_get_notes_comments = AsyncMock()
    else:
        client.search_info_by_keyword.side_effect = [nonempty, empty]
        monkeypatch.setattr(module.douyin_store, "update_douyin_aweme", AsyncMock())
        crawler.get_aweme_media = AsyncMock()
        crawler.batch_get_note_comments = AsyncMock()
    setattr(crawler, client_name, client)
    crawler._browser_search_items = AsyncMock(return_value=[])

    monkeypatch.setattr(module.config, "KEYWORDS", keywords)
    monkeypatch.setattr(module.config, "START_PAGE", 1)
    monkeypatch.setattr(module.config, "CRAWLER_MAX_NOTES_COUNT", maximum)
    monkeypatch.setattr(module.config, "CRAWLER_MAX_SLEEP_SEC", 0)
    if client_name == "wb_client":
        monkeypatch.setattr(module.config, "WEIBO_SEARCH_TYPE", "default")
    else:
        monkeypatch.setattr(module.config, "PUBLISH_TIME_TYPE", 0)

    asyncio.run(crawler.search())

    outcome = structured_entry._successful_outcome(crawler)
    assert crawler.fetched_item_count == 1
    assert outcome["fetch_state"] == "completed"
    assert outcome["response_class"] == "success"


@pytest.mark.parametrize(
    ("module_name", "crawler_name", "client_name", "nonempty", "empty"),
    [
        (
            "media_platform.weibo.core",
            "WeiboCrawler",
            "wb_client",
            {"cards": [{"card_type": 9, "mblog": {"id": "wb-1"}}]},
            {"cards": []},
        ),
        (
            "media_platform.douyin.core",
            "DouYinCrawler",
            "dy_client",
            {"data": [{"aweme_info": {"aweme_id": "dy-1"}}], "extra": {}},
            {"data": []},
        ),
    ],
)
@pytest.mark.parametrize(
    ("keywords", "maximum"),
    [("first", 2), ("first,second", 1)],
    ids=("later-page-empty", "later-keyword-empty"),
)
def test_platform_run_with_any_saved_item_is_not_reclassified_empty(
    monkeypatch,
    module_name,
    crawler_name,
    client_name,
    nonempty,
    empty,
    keywords,
    maximum,
):
    module = importlib.import_module(module_name)
    structured_entry = importlib.import_module("structured_entry")
    crawler = object.__new__(getattr(module, crawler_name))
    client = AsyncMock()
    if client_name == "wb_client":
        client.get_note_by_keyword.side_effect = [nonempty, empty]
        monkeypatch.setattr(module.weibo_store, "update_weibo_note", AsyncMock())
        crawler.get_note_images = AsyncMock()
        crawler.batch_get_notes_comments = AsyncMock()
    else:
        client.search_info_by_keyword.side_effect = [nonempty, empty]
        monkeypatch.setattr(module.douyin_store, "update_douyin_aweme", AsyncMock())
        crawler.get_aweme_media = AsyncMock()
        crawler.batch_get_note_comments = AsyncMock()
    setattr(crawler, client_name, client)
    crawler._browser_search_items = AsyncMock(return_value=[])

    monkeypatch.setattr(module.config, "KEYWORDS", keywords)
    monkeypatch.setattr(module.config, "START_PAGE", 1)
    monkeypatch.setattr(module.config, "CRAWLER_MAX_NOTES_COUNT", maximum)
    monkeypatch.setattr(module.config, "CRAWLER_MAX_SLEEP_SEC", 0)
    if client_name == "wb_client":
        monkeypatch.setattr(module.config, "WEIBO_SEARCH_TYPE", "default")
    else:
        monkeypatch.setattr(module.config, "PUBLISH_TIME_TYPE", 0)

    asyncio.run(crawler.search())

    outcome = structured_entry._successful_outcome(crawler)
    assert crawler.fetched_item_count == 1
    assert outcome["fetch_state"] == "completed"
    assert outcome["response_class"] == "success"
