import asyncio
import importlib
import sys
from pathlib import Path

import pytest


MEDIA_CRAWLER_ROOT = (
    Path(__file__).parents[1]
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
)


class FakeLocator:
    def __init__(self, visible=False, error=None):
        self.visible = visible
        self.error = error

    async def is_visible(self):
        if self.error is not None:
            raise self.error
        return self.visible


class FakePage:
    def __init__(self, *, login_visible=False, body_visible=True, error=None):
        self.login_visible = login_visible
        self.body_visible = body_visible
        self.error = error
        self.url = "https://www.xiaohongshu.com/explore"

    def locator(self, selector):
        visible = self.body_visible if selector == "body" else self.login_visible
        return FakeLocator(visible=visible, error=self.error)

    async def evaluate(self, _script):
        return {"b1": "device-state"}


def _client(*, cookie=True, login_visible=False, body_visible=True, page_error=None):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("media_platform.xhs.client")
    client = object.__new__(module.XiaoHongShuClient)
    client.cookie_dict = {"web_session": "present"} if cookie else {}
    client.playwright_page = FakePage(
        login_visible=login_visible,
        body_visible=body_visible,
        error=page_error,
    )
    return client


def test_xhs_cached_session_requires_cookie_and_absent_login_ui():
    assert asyncio.run(_client().cached_session_looks_authenticated()) is True
    assert asyncio.run(
        _client(cookie=False).cached_session_looks_authenticated()
    ) is False
    assert asyncio.run(
        _client(login_visible=True).cached_session_looks_authenticated()
    ) is False
    assert asyncio.run(
        _client(body_visible=False).cached_session_looks_authenticated()
    ) is False


def test_xhs_cached_session_does_not_bypass_uninspectable_page():
    with pytest.raises(RuntimeError, match="page unavailable"):
        asyncio.run(
            _client(page_error=RuntimeError("page unavailable")).cached_session_looks_authenticated()
        )


def test_xhs_api_probe_error_uses_verified_cached_session(monkeypatch):
    client = _client()

    async def fail_search(*args, **kwargs):
        raise RuntimeError("api unavailable")

    monkeypatch.setattr(client, "get_note_by_keyword", fail_search)

    assert asyncio.run(client.probe_login_state()) is True


def test_xhs_api_probe_error_maps_visible_login_ui_to_unauthenticated(monkeypatch):
    client = _client(cookie=False, login_visible=True)

    async def fail_search(*args, **kwargs):
        raise RuntimeError("api unavailable")

    monkeypatch.setattr(client, "get_note_by_keyword", fail_search)

    assert asyncio.run(client.probe_login_state()) is False


def test_xhs_empty_search_is_indeterminate_not_unauthenticated(monkeypatch):
    from tools.session_probe import LoginStatus

    client = _client()

    async def empty_search(*args, **kwargs):
        return {"items": []}

    monkeypatch.setattr(client, "get_note_by_keyword", empty_search)

    result = asyncio.run(client.combined_login_probe())

    assert result.status is LoginStatus.INDETERMINATE
    assert result.reason == "api_probe_empty"


def test_xhs_update_session_keeps_local_storage_for_followup_signing():
    client = _client()
    client.headers = {}

    class Context:
        async def cookies(self):
            return [{"name": "web_session", "value": "secret"}]

    asyncio.run(client.update_cookies(Context()))

    assert client.cookie_dict == {"web_session": "secret"}
    assert client.local_storage == {"b1": "device-state"}
