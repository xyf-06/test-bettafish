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


class _FakeResponse:
    def json(self):
        return {
            "ok": 0,
            "msg": "这里还没有内容",
            "data": {"cards": []},
        }


class _FakeAsyncClient:
    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def request(self, *args, **kwargs):
        return _FakeResponse()


class _CaptchaResponse:
    status_code = 461
    headers = {}


class _CaptchaAsyncClient(_FakeAsyncClient):
    async def request(self, *args, **kwargs):
        return _CaptchaResponse()


def _import_media_module(name):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module(name)


def test_weibo_search_empty_cards_is_a_truthful_empty_result(monkeypatch):
    module = _import_media_module("media_platform.weibo.client")
    client = object.__new__(module.WeiboClient)
    client.proxy = None
    client.timeout = 1
    client._host = "https://m.weibo.cn"
    client.headers = {}
    monkeypatch.setattr(module.httpx, "AsyncClient", _FakeAsyncClient)

    result = asyncio.run(client.get_note_by_keyword("人工智能"))

    assert result == {"cards": []}


def test_xhs_signature_is_not_written_to_stdout(capsys):
    module = _import_media_module("media_platform.xhs.secsign")

    class FakePage:
        async def evaluate(self, *args):
            return "opaque-signature-material"

    token = asyncio.run(
        module.seccore_signv2_playwright(FakePage(), "/api/search", {"keyword": "test"})
    )

    assert token.startswith("XYS_")
    assert capsys.readouterr().out == ""


def test_xhs_captcha_response_without_optional_headers_is_not_a_key_error(monkeypatch):
    module = _import_media_module("media_platform.xhs.client")
    client = object.__new__(module.XiaoHongShuClient)
    client.proxy = None
    client.timeout = 1
    monkeypatch.setattr(module.httpx, "AsyncClient", _CaptchaAsyncClient)

    with pytest.raises(module.VerificationRequired) as exc_info:
        asyncio.run(client.request("GET", "https://example.invalid"))

    assert "verification required" in str(exc_info.value).lower()
