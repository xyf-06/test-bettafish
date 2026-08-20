import asyncio
import importlib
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


class CaptchaResponse:
    status_code = 461
    headers = {}


class CaptchaClient:
    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def request(self, *args, **kwargs):
        return CaptchaResponse()


def test_xhs_verification_response_is_not_retried(monkeypatch):
    module = importlib.import_module("media_platform.xhs.client")
    client = object.__new__(module.XiaoHongShuClient)
    client.proxy = None
    client.timeout = 1
    monkeypatch.setattr(module.httpx, "AsyncClient", CaptchaClient)

    with pytest.raises(module.VerificationRequired):
        asyncio.run(client.request("GET", "https://example.invalid"))


def test_xhs_verification_log_does_not_include_optional_header_value(
    monkeypatch, caplog
):
    module = importlib.import_module("media_platform.xhs.client")

    class Response(CaptchaResponse):
        headers = {"Verifytype": "secret-verification-material"}

    class Client(CaptchaClient):
        async def request(self, *args, **kwargs):
            return Response()

    client = object.__new__(module.XiaoHongShuClient)
    client.proxy = None
    client.timeout = 1
    monkeypatch.setattr(module.httpx, "AsyncClient", Client)

    with caplog.at_level(logging.ERROR, logger="MediaCrawler"):
        with pytest.raises(module.VerificationRequired):
            asyncio.run(client.request("GET", "https://example.invalid"))

    assert "verification required" in caplog.text.lower()
    assert "secret-verification-material" not in caplog.text


def _crawler(module):
    crawler = object.__new__(module.XiaoHongShuCrawler)
    crawler.browser_context = object()
    crawler.xhs_client = type(
        "Client",
        (),
        {
            "update_cookies": AsyncMock(),
            "_api_probe_has_items": AsyncMock(return_value=True),
        },
    )()
    crawler.wait_for_verification = AsyncMock()
    return crawler


def test_xhs_verification_recovery_requires_explicit_opt_in(monkeypatch):
    module = importlib.import_module("media_platform.xhs.core")
    crawler = _crawler(module)
    monkeypatch.delenv("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", raising=False)

    with pytest.raises(module.VerificationRequired):
        asyncio.run(
            crawler.recover_verification_once(module.VerificationRequired("verification"))
        )

    crawler.wait_for_verification.assert_not_awaited()
    crawler.xhs_client.update_cookies.assert_not_awaited()
    crawler.xhs_client._api_probe_has_items.assert_not_awaited()


def test_xhs_verification_recovery_syncs_then_reprobes_exactly_once(monkeypatch):
    module = importlib.import_module("media_platform.xhs.core")
    crawler = _crawler(module)
    monkeypatch.setenv("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", "true")

    recovered = asyncio.run(
        crawler.recover_verification_once(module.VerificationRequired("verification"))
    )

    assert recovered is True
    crawler.wait_for_verification.assert_awaited_once()
    crawler.xhs_client.update_cookies.assert_awaited_once_with(crawler.browser_context)
    crawler.xhs_client._api_probe_has_items.assert_awaited_once_with()

    with pytest.raises(module.VerificationRequired):
        asyncio.run(
            crawler.recover_verification_once(module.VerificationRequired("verification"))
        )

    crawler.xhs_client._api_probe_has_items.assert_awaited_once_with()


def test_xhs_verification_recovery_stays_required_when_reprobe_is_empty(monkeypatch):
    module = importlib.import_module("media_platform.xhs.core")
    crawler = _crawler(module)
    crawler.xhs_client._api_probe_has_items.return_value = False
    monkeypatch.setenv("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", "true")

    with pytest.raises(module.VerificationRequired):
        asyncio.run(
            crawler.recover_verification_once(module.VerificationRequired("verification"))
        )

    crawler.xhs_client._api_probe_has_items.assert_awaited_once_with()


def test_xhs_verification_wait_can_reach_its_configured_deadline(monkeypatch):
    module = importlib.import_module("media_platform.xhs.core")
    crawler = _crawler(module)
    monkeypatch.setenv("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", "true")
    monkeypatch.setenv("MINDSPIDER_VERIFICATION_WAIT_SEC", "0.01")

    async def use_full_wait():
        await asyncio.sleep(0.01)

    crawler.wait_for_verification = AsyncMock(side_effect=use_full_wait)

    assert asyncio.run(
        crawler.recover_verification_once(module.VerificationRequired("verification"))
    ) is True


def test_xhs_invalid_verification_wait_setting_stays_classified(monkeypatch):
    module = importlib.import_module("media_platform.xhs.core")
    crawler = _crawler(module)
    monkeypatch.setenv("MINDSPIDER_ALLOW_INTERACTIVE_LOGIN", "true")
    monkeypatch.setenv("MINDSPIDER_VERIFICATION_WAIT_SEC", "invalid")

    assert crawler._verification_wait_seconds() == 120.0
    assert asyncio.run(
        crawler.recover_verification_once(module.VerificationRequired("verification"))
    ) is True
