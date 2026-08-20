import asyncio
import sys
from pathlib import Path


MEDIA_CRAWLER_ROOT = (
    Path(__file__).parents[1]
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
)
if str(MEDIA_CRAWLER_ROOT) not in sys.path:
    sys.path.insert(0, str(MEDIA_CRAWLER_ROOT))

from tools.session_probe import LoginStatus, probe_combined_login_state
from tools.session_sync import sync_client_session


class Locator:
    def __init__(self, visible):
        self.visible = visible

    async def is_visible(self):
        return self.visible


class Page:
    def __init__(self, *, login_visible=False, body_visible=True):
        self.url = "https://platform.example/search"
        self.login_visible = login_visible
        self.body_visible = body_visible

    def locator(self, selector):
        return Locator(self.body_visible if selector == "body" else self.login_visible)

    async def evaluate(self, _script):
        return {"HasUserLogin": "1", "device_id": "device-value"}


class BrowserContext:
    async def cookies(self):
        return [
            {"name": "session", "value": "cookie-value"},
            {"name": "locale", "value": "zh-CN"},
        ]


class Client:
    def __init__(self):
        self.headers = {}
        self.cookie_dict = {}


def test_login_control_has_precedence_over_api_probe():
    calls = []

    async def api_probe():
        calls.append("api")
        return True

    result = asyncio.run(
        probe_combined_login_state(
            "xhs",
            Page(login_visible=True),
            ("login",),
            api_probe,
        )
    )

    assert result.status is LoginStatus.UNAUTHENTICATED
    assert calls == []


def test_empty_search_probe_does_not_imply_logout():
    async def empty_search():
        return False

    result = asyncio.run(
        probe_combined_login_state("xhs", Page(), ("login",), empty_search)
    )

    assert result.status is LoginStatus.INDETERMINATE
    assert result.reason == "api_probe_empty"


def test_uninspectable_page_and_api_error_is_indeterminate():
    page = Page(body_visible=False)

    async def failed_probe():
        raise RuntimeError("network unavailable")

    result = asyncio.run(
        probe_combined_login_state("dy", page, ("login",), failed_probe)
    )

    assert result.status is LoginStatus.INDETERMINATE
    assert "network unavailable" in result.reason


def test_verification_error_has_distinct_login_state():
    async def verification_probe():
        raise RuntimeError("Verification required by platform")

    result = asyncio.run(
        probe_combined_login_state("xhs", Page(), ("login",), verification_probe)
    )

    assert result.status is LoginStatus.VERIFICATION_REQUIRED


def test_session_sync_updates_cookie_and_local_storage_snapshots():
    client = Client()

    snapshot = asyncio.run(sync_client_session(client, BrowserContext(), Page()))

    assert client.headers["Cookie"] == "session=cookie-value; locale=zh-CN"
    assert client.cookie_dict == {"session": "cookie-value", "locale": "zh-CN"}
    assert client.local_storage == {
        "HasUserLogin": "1",
        "device_id": "device-value",
    }
    assert snapshot.cookie_names == ("locale", "session")
    assert snapshot.local_storage_keys == ("HasUserLogin", "device_id")
    assert "cookie-value" not in repr(snapshot)
