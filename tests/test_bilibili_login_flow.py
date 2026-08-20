import asyncio
import importlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MEDIACRAWLER_ROOT = (
    PROJECT_ROOT / "MindSpider" / "DeepSentimentCrawling" / "MediaCrawler"
)
if str(MEDIACRAWLER_ROOT) not in sys.path:
    sys.path.insert(0, str(MEDIACRAWLER_ROOT))


def _import_mediacrawler_module(module_name):
    current_config = sys.modules.get("config")
    if current_config is not None:
        current_config_path = Path(getattr(current_config, "__file__", ""))
        if current_config_path.name == "config.py":
            sys.modules.pop("config", None)

    mediacrawler_root = str(MEDIACRAWLER_ROOT)
    if mediacrawler_root in sys.path:
        sys.path.remove(mediacrawler_root)
    sys.path.insert(0, mediacrawler_root)
    return importlib.import_module(module_name)


class _FakePlaywrightContext:
    async def __aenter__(self):
        return SimpleNamespace(chromium=SimpleNamespace())

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _configure_crawler(monkeypatch, module, pong_results):
    crawler = object.__new__(module.BilibiliCrawler)
    crawler.cdp_manager = None
    crawler.index_url = "https://www.bilibili.com"
    crawler.user_agent = "test-agent"

    page = SimpleNamespace(goto=AsyncMock())
    context = SimpleNamespace(new_page=AsyncMock(return_value=page))
    client = SimpleNamespace(
        pong=AsyncMock(side_effect=pong_results),
        update_cookies=AsyncMock(),
    )
    login_calls = []

    class Login:
        def __init__(self, **kwargs):
            pass

        async def begin(self, **kwargs):
            login_calls.append(kwargs)

    crawler.launch_browser_with_cdp = AsyncMock(return_value=context)
    crawler.create_bilibili_client = AsyncMock(return_value=client)
    crawler.search = AsyncMock()

    monkeypatch.setattr(module, "async_playwright", lambda: _FakePlaywrightContext())
    monkeypatch.setattr(module, "BilibiliLogin", Login)
    monkeypatch.setattr(module.config, "ENABLE_IP_PROXY", False)
    monkeypatch.setattr(module.config, "ENABLE_CDP_MODE", True)
    monkeypatch.setattr(module.config, "CDP_HEADLESS", False)
    monkeypatch.setattr(module.config, "LOGIN_TYPE", "qrcode")
    monkeypatch.setattr(module.config, "COOKIES", "")
    monkeypatch.setattr(module.config, "CRAWLER_TYPE", "search")
    monkeypatch.setenv("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", "true")
    return crawler, context, client, login_calls


def test_bilibili_login_begin_forwards_force_qrcode(monkeypatch):
    module = _import_mediacrawler_module("media_platform.bilibili.login")
    login = module.BilibiliLogin(
        login_type="qrcode",
        browser_context=SimpleNamespace(),
        context_page=SimpleNamespace(),
    )
    login.login_by_qrcode = AsyncMock()

    asyncio.run(login.begin(force_qrcode=True))

    login.login_by_qrcode.assert_awaited_once_with(force_qrcode=True)


def test_bilibili_interactive_login_forces_qrcode_and_reprobes(monkeypatch):
    module = _import_mediacrawler_module("media_platform.bilibili.core")
    crawler, context, client, login_calls = _configure_crawler(
        monkeypatch,
        module,
        [False, True],
    )

    try:
        asyncio.run(crawler.start())
    finally:
        os.environ.pop("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", None)

    assert login_calls == [{"force_qrcode": True}]
    assert client.pong.await_count == 2
    client.update_cookies.assert_awaited_once_with(browser_context=context)
    crawler.search.assert_awaited_once_with()


def test_bilibili_interactive_login_stops_when_api_reprobe_fails(monkeypatch):
    module = _import_mediacrawler_module("media_platform.bilibili.core")
    crawler, context, client, login_calls = _configure_crawler(
        monkeypatch,
        module,
        [False, False],
    )

    try:
        with pytest.raises(RuntimeError, match="did not pass API authentication"):
            asyncio.run(crawler.start())
    finally:
        os.environ.pop("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", None)

    assert login_calls == [{"force_qrcode": True}]
    assert client.pong.await_count == 2
    client.update_cookies.assert_awaited_once_with(browser_context=context)
    crawler.search.assert_not_awaited()
