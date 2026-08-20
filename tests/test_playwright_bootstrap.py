import importlib
import os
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


def test_configure_playwright_nodejs_path_prefers_system_node_when_unset(monkeypatch):
    module = importlib.import_module("tools.playwright_bootstrap")

    monkeypatch.delenv("PLAYWRIGHT_NODEJS_PATH", raising=False)
    monkeypatch.setattr(
        module.shutil,
        "which",
        lambda name: r"C:\\Program Files\\nodejs\\node.exe" if name == "node" else None,
    )

    result = module.configure_playwright_nodejs_path()

    assert result == r"C:\\Program Files\\nodejs\\node.exe"
    assert os.environ["PLAYWRIGHT_NODEJS_PATH"] == result


def test_configure_playwright_nodejs_path_keeps_explicit_value(monkeypatch):
    module = importlib.import_module("tools.playwright_bootstrap")

    monkeypatch.setenv("PLAYWRIGHT_NODEJS_PATH", r"D:\\custom\\node.exe")
    monkeypatch.setattr(
        module.shutil,
        "which",
        lambda name: r"C:\\Program Files\\nodejs\\node.exe" if name == "node" else None,
    )

    result = module.configure_playwright_nodejs_path()

    assert result == r"D:\\custom\\node.exe"
    assert os.environ["PLAYWRIGHT_NODEJS_PATH"] == r"D:\\custom\\node.exe"


def test_app_runner_initializes_playwright_node_path_before_event_loop(monkeypatch):
    module = importlib.import_module("tools.app_runner")

    called = {}

    async def app_main():
        return None

    async def app_cleanup():
        return None

    def fake_configure():
        called["configured"] = True
        return r"C:\\Program Files\\nodejs\\node.exe"

    def fake_run(coro):
        called["asyncio_run"] = True
        if hasattr(coro, "close"):
            coro.close()
        return None

    monkeypatch.setattr(module, "configure_playwright_nodejs_path", fake_configure)
    monkeypatch.setattr(module.asyncio, "run", fake_run)

    module.run(app_main, app_cleanup)

    assert called == {"configured": True, "asyncio_run": True}
