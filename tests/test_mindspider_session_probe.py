import asyncio
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MEDIACRAWLER_ROOT = PROJECT_ROOT / "MindSpider" / "DeepSentimentCrawling" / "MediaCrawler"
if str(MEDIACRAWLER_ROOT) not in sys.path:
    sys.path.insert(0, str(MEDIACRAWLER_ROOT))

from tools.session_probe import LoginStatus, probe_login_state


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
