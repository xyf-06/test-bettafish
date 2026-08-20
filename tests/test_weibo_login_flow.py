import asyncio
import importlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock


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


def test_weibo_interactive_login_forces_qrcode_after_failed_api_probe(monkeypatch):
    module = _import_mediacrawler_module("media_platform.weibo.core")
    crawler = object.__new__(module.WeiboCrawler)
    crawler.cdp_manager = None
    crawler.mobile_index_url = "https://m.weibo.cn"
    crawler.mobile_user_agent = "test-agent"

    page = SimpleNamespace(goto=AsyncMock())
    context = SimpleNamespace(new_page=AsyncMock(return_value=page))
    client = SimpleNamespace(
        pong=AsyncMock(return_value=False),
        update_cookies=AsyncMock(),
    )
    login_calls = []

    class Login:
        def __init__(self, **kwargs):
            pass

        async def begin(self, **kwargs):
            login_calls.append(kwargs)

    crawler.launch_browser_with_cdp = AsyncMock(return_value=context)
    crawler.create_weibo_client = AsyncMock(return_value=client)
    crawler.search = AsyncMock()

    monkeypatch.setattr(module, "async_playwright", lambda: _FakePlaywrightContext())
    monkeypatch.setattr(module, "WeiboLogin", Login)
    monkeypatch.setattr(module.config, "ENABLE_IP_PROXY", False)
    monkeypatch.setattr(module.config, "ENABLE_CDP_MODE", True)
    monkeypatch.setattr(module.config, "CDP_HEADLESS", False)
    monkeypatch.setattr(module.config, "LOGIN_TYPE", "qrcode")
    monkeypatch.setattr(module.config, "COOKIES", "")
    monkeypatch.setattr(module.config, "CRAWLER_TYPE", "search")
    monkeypatch.setenv("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", "true")

    try:
        asyncio.run(crawler.start())
    finally:
        os.environ.pop("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", None)

    assert login_calls == [{"force_qrcode": True}]
    client.update_cookies.assert_awaited_once_with(browser_context=context)
    crawler.search.assert_awaited_once_with()
