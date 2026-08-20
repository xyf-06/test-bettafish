import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MEDIACRAWLER_ROOT = PROJECT_ROOT / "MindSpider" / "DeepSentimentCrawling" / "MediaCrawler"
if str(MEDIACRAWLER_ROOT) not in sys.path:
    sys.path.insert(0, str(MEDIACRAWLER_ROOT))

from tools.session_probe import (
    LoginProbeResult,
    LoginStatus,
    choose_login_action,
    probe_login_state,
)
from tools.crawler_limits import bounded_items


def test_douyin_search_does_not_raise_requested_limit_to_page_size():
    old_config = sys.modules.pop("config", None)
    sys.path.insert(0, str(MEDIACRAWLER_ROOT))
    try:
        from media_platform.douyin import core as douyin_core
    finally:
        sys.path.remove(str(MEDIACRAWLER_ROOT))
        if old_config is not None:
            sys.modules["config"] = old_config

    class FakeDouYinClient:
        def __init__(self):
            self.search_calls = 0

        async def search_info_by_keyword(self, **kwargs):
            self.search_calls += 1
            return {
                "data": [
                    {"aweme_info": {"aweme_id": str(index)}}
                    for index in range(10)
                ],
                "extra": {"logid": "test-search"},
            }

    crawler = object.__new__(douyin_core.DouYinCrawler)
    crawler.dy_client = FakeDouYinClient()
    crawler.get_aweme_media = AsyncMock()
    crawler.batch_get_note_comments = AsyncMock()
    stored_aweme_ids = []

    async def record_aweme(*, aweme_item):
        stored_aweme_ids.append(aweme_item["aweme_id"])

    with (
        patch.object(douyin_core.config, "KEYWORDS", "test"),
        patch.object(douyin_core.config, "START_PAGE", 1),
        patch.object(douyin_core.config, "CRAWLER_MAX_NOTES_COUNT", 2),
        patch.object(douyin_core.config, "CRAWLER_MAX_SLEEP_SEC", 0),
        patch.object(douyin_core.douyin_store, "update_douyin_aweme", record_aweme),
        patch.object(douyin_core.asyncio, "sleep", AsyncMock()),
    ):
        asyncio.run(crawler.search())

    assert crawler.dy_client.search_calls == 1
    assert stored_aweme_ids == ["0", "1"]
    crawler.batch_get_note_comments.assert_awaited_once_with(["0", "1"])


def test_probe_maps_true_to_authenticated():
    async def check():
        return True

    result = asyncio.run(probe_login_state("wb", check))

    assert result.status is LoginStatus.AUTHENTICATED
    assert result.reason == ""


def test_probe_maps_false_to_unauthenticated():
    async def check():
        return False

    result = asyncio.run(probe_login_state("zhihu", check))

    assert result.status is LoginStatus.UNAUTHENTICATED


def test_probe_maps_exception_to_probe_error():
    async def check():
        raise KeyError("success")

    result = asyncio.run(probe_login_state("xhs", check))

    assert result.status is LoginStatus.PROBE_ERROR
    assert result.reason == "KeyError: 'success'"


def test_probe_maps_verification_error_to_verification_required():
    async def check():
        raise RuntimeError("Verification required by Xiaohongshu")

    result = asyncio.run(probe_login_state("xhs", check))

    assert result.status is LoginStatus.VERIFICATION_REQUIRED
    assert "Verification required" in result.reason


def test_probe_error_never_calls_interactive_login():
    decision = choose_login_action(
        LoginProbeResult("xhs", LoginStatus.PROBE_ERROR, "KeyError: 'success'"),
        interactive_allowed=True,
    )

    assert decision.action == "fail"
    assert "KeyError" in decision.error


def test_verification_required_enters_interactive_recovery_when_enabled():
    decision = choose_login_action(
        LoginProbeResult("xhs", LoginStatus.VERIFICATION_REQUIRED, "verification"),
        interactive_allowed=True,
    )

    assert decision.action == "interactive_verification"


def test_verification_required_stays_blocked_when_recovery_is_disabled():
    decision = choose_login_action(
        LoginProbeResult("xhs", LoginStatus.VERIFICATION_REQUIRED, "verification"),
        interactive_allowed=False,
    )

    assert decision.action == "fail"
    assert "verification" in decision.error.lower()


def test_unauthenticated_profile_uses_interactive_login_only_when_enabled():
    probe = LoginProbeResult("xhs", LoginStatus.UNAUTHENTICATED)

    assert choose_login_action(probe, interactive_allowed=True).action == "interactive_login"
    assert choose_login_action(probe, interactive_allowed=False).action == "fail"


def test_bounded_items_keeps_only_requested_remainder():
    assert bounded_items(list(range(20)), requested_limit=2) == [0, 1]
    assert bounded_items(list(range(20)), requested_limit=5, already_kept=3) == [0, 1]
