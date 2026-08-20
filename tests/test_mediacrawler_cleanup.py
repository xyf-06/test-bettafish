import asyncio
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


MEDIA_CRAWLER_ROOT = (
    Path(__file__).parents[1]
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
)


def test_mediacrawler_main_closes_browser_on_crawler_failure(monkeypatch):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("main")

    fake_crawler = SimpleNamespace(
        start=AsyncMock(side_effect=RuntimeError("crawl failed")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(
        module.CrawlerFactory,
        "create_crawler",
        staticmethod(lambda platform: fake_crawler),
    )
    monkeypatch.setattr(
        module.cmd_arg,
        "parse_cmd",
        AsyncMock(return_value=SimpleNamespace(init_db=None)),
    )
    monkeypatch.setattr(module.config, "SAVE_DATA_OPTION", "json")
    module.crawler = None

    with pytest.raises(RuntimeError, match="crawl failed"):
        asyncio.run(module.main())

    fake_crawler.close.assert_awaited_once_with()


@pytest.mark.parametrize(
    ("module_name", "crawler_name"),
    [
        ("media_platform.douyin.core", "DouYinCrawler"),
        ("media_platform.bilibili.core", "BilibiliCrawler"),
        ("media_platform.weibo.core", "WeiboCrawler"),
        ("media_platform.zhihu.core", "ZhihuCrawler"),
        ("media_platform.kuaishou.core", "KuaishouCrawler"),
        ("media_platform.tieba.core", "TieBaCrawler"),
        ("media_platform.xhs.core", "XiaoHongShuCrawler"),
    ],
)
def test_cdp_fallback_closes_standard_context(
    monkeypatch, module_name, crawler_name
):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module(module_name)
    crawler_class = getattr(module, crawler_name)
    crawler = object.__new__(crawler_class)

    fallback_context = SimpleNamespace(close=AsyncMock())
    crawler.launch_browser = AsyncMock(return_value=fallback_context)
    crawler.browser_context = None
    crawler.cdp_manager = None
    created_managers = []

    class FailingManager:
        def __init__(self):
            self.cleanup = AsyncMock()
            created_managers.append(self)

        async def launch_and_connect(self, **kwargs):
            raise RuntimeError("cdp unavailable")

    monkeypatch.setattr(module, "CDPBrowserManager", FailingManager)
    playwright = SimpleNamespace(chromium=SimpleNamespace())

    result = asyncio.run(
        crawler.launch_browser_with_cdp(playwright, None, None, headless=True)
    )
    crawler.browser_context = result
    asyncio.run(crawler.close())

    assert result is fallback_context
    assert len(created_managers) == 1
    created_managers[0].cleanup.assert_awaited_once_with()
    assert crawler.cdp_manager is None
    fallback_context.close.assert_awaited_once_with()


def test_cdp_ready_after_launcher_process_handoff(monkeypatch):
    """A Chrome launcher process may exit cleanly after handing off to Chrome."""
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("tools.browser_launcher")
    launcher = module.BrowserLauncher()
    handed_off_process = SimpleNamespace(pid=1234, poll=lambda: 0)
    launcher.browser_process = handed_off_process
    monkeypatch.setattr(launcher, "_is_cdp_json_version_ready", lambda port: True)

    assert launcher.wait_for_browser_ready(9222, timeout=1, process=handed_off_process)


def test_cdp_profile_lock_exit_code_is_reported_as_busy(monkeypatch, tmp_path):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("tools.browser_launcher")
    launcher = module.BrowserLauncher()
    launcher.user_data_dir = str(tmp_path / "cdp_bili_user_data_dir")
    locked_process = SimpleNamespace(pid=1235, poll=lambda: 21)
    monkeypatch.setattr(launcher, "_is_cdp_json_version_ready", lambda port: False)

    with pytest.raises(module.CDPProfileBusyError, match="占用"):
        launcher.wait_for_browser_ready(9222, timeout=1, process=locked_process)


def test_interactive_login_enables_interactive_login_for_child(monkeypatch):
    root = str(Path(__file__).parents[1] / "MindSpider" / "DeepSentimentCrawling")
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("platform_crawler")
    crawler = object.__new__(module.PlatformCrawler)
    run_crawler = Mock(return_value={"success": True})
    monkeypatch.setattr(crawler, "run_crawler", run_crawler)

    result = crawler.run_interactive_login("bili", "qrcode")

    assert result == {"success": True}
    run_crawler.assert_called_once_with(
        "bili",
        ["bili login check"],
        login_type="qrcode",
        max_notes=1,
        interactive_login=True,
        allow_interactive_login=True,
    )


def test_cleanup_terminates_matching_cdp_profile_after_launcher_parent_exits(
    monkeypatch, tmp_path
):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("tools.browser_launcher")
    launcher = module.BrowserLauncher()
    profile_dir = tmp_path / "cdp_bili_user_data_dir"
    launcher.user_data_dir = str(profile_dir)
    launcher.browser_process = SimpleNamespace(pid=100, poll=lambda: 0)
    matching_process = SimpleNamespace(pid=200)
    monkeypatch.setattr(
        launcher, "_find_profile_processes", lambda path: [matching_process], raising=False
    )
    monkeypatch.setattr(launcher, "_is_cdp_process", lambda process: True)
    run = Mock()
    monkeypatch.setattr(module.subprocess, "run", run)

    launcher.cleanup()

    assert any(
        call.args and call.args[0] == ["taskkill", "/F", "/T", "/PID", "200"]
        for call in run.call_args_list
    )


def test_profile_preflight_rejects_non_cdp_process_without_terminating_it(
    monkeypatch, tmp_path
):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("tools.browser_launcher")
    launcher = module.BrowserLauncher()
    profile_dir = tmp_path / "cdp_bili_user_data_dir"
    matching_non_cdp_process = SimpleNamespace(pid=300)
    monkeypatch.setattr(
        launcher,
        "_find_profile_processes",
        lambda path: [matching_non_cdp_process],
        raising=False,
    )
    monkeypatch.setattr(
        launcher,
        "_is_cdp_process",
        lambda process: False,
        raising=False,
    )

    with pytest.raises(module.CDPProfileBusyError, match="占用"):
        launcher.prepare_profile(str(profile_dir))


def test_profile_preflight_ignores_non_cdp_children_of_owned_root(
    monkeypatch, tmp_path
):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("tools.browser_launcher")
    launcher = module.BrowserLauncher()
    profile_dir = tmp_path / "cdp_bili_user_data_dir"
    cdp_root = SimpleNamespace(pid=400, _ppid=1)
    renderer_child = SimpleNamespace(pid=401, _ppid=400)
    snapshots = iter(([cdp_root, renderer_child], []))
    monkeypatch.setattr(
        launcher,
        "_find_profile_processes",
        lambda path: next(snapshots),
        raising=False,
    )
    monkeypatch.setattr(
        launcher,
        "_is_cdp_process",
        lambda process: process is cdp_root,
    )
    run = Mock()
    monkeypatch.setattr(module.subprocess, "run", run)

    launcher.prepare_profile(str(profile_dir))

    assert any(
        call.args and call.args[0] == ["taskkill", "/F", "/T", "/PID", "400"]
        for call in run.call_args_list
    )


def test_profile_lock_rejects_concurrent_owner(tmp_path):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("tools.browser_launcher")
    profile_dir = tmp_path / "cdp_bili_user_data_dir"
    first = module.BrowserLauncher()
    second = module.BrowserLauncher()

    first.acquire_profile_lock(str(profile_dir))
    try:
        with pytest.raises(module.CDPProfileBusyError, match="并发"):
            second.acquire_profile_lock(str(profile_dir))
    finally:
        first.release_profile_lock()
        second.release_profile_lock()


@pytest.mark.parametrize(
    ("module_name", "crawler_name"),
    [
        ("media_platform.douyin.core", "DouYinCrawler"),
        ("media_platform.bilibili.core", "BilibiliCrawler"),
        ("media_platform.weibo.core", "WeiboCrawler"),
        ("media_platform.zhihu.core", "ZhihuCrawler"),
        ("media_platform.kuaishou.core", "KuaishouCrawler"),
        ("media_platform.tieba.core", "TieBaCrawler"),
        ("media_platform.xhs.core", "XiaoHongShuCrawler"),
    ],
)
def test_profile_busy_error_does_not_fallback_to_standard_browser(
    monkeypatch, module_name, crawler_name
):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module(module_name)
    crawler_class = getattr(module, crawler_name)
    crawler = object.__new__(crawler_class)

    fallback_context = SimpleNamespace(close=AsyncMock())
    crawler.launch_browser = AsyncMock(return_value=fallback_context)
    crawler.browser_context = None
    crawler.cdp_manager = None
    created_managers = []

    class BusyManager:
        def __init__(self):
            self.cleanup = AsyncMock()
            created_managers.append(self)

        async def launch_and_connect(self, **kwargs):
            raise module.CDPProfileBusyError("CDP 配置目录被占用")

    monkeypatch.setattr(module, "CDPBrowserManager", BusyManager)
    playwright = SimpleNamespace(chromium=SimpleNamespace())

    with pytest.raises(module.CDPProfileBusyError, match="占用"):
        asyncio.run(
            crawler.launch_browser_with_cdp(playwright, None, None, headless=True)
        )

    assert len(created_managers) == 1
    created_managers[0].cleanup.assert_awaited_once_with()
    crawler.launch_browser.assert_not_awaited()


@pytest.mark.parametrize(
    ("module_name", "crawler_name"),
    [
        ("media_platform.douyin.core", "DouYinCrawler"),
        ("media_platform.bilibili.core", "BilibiliCrawler"),
        ("media_platform.weibo.core", "WeiboCrawler"),
        ("media_platform.zhihu.core", "ZhihuCrawler"),
        ("media_platform.kuaishou.core", "KuaishouCrawler"),
        ("media_platform.tieba.core", "TieBaCrawler"),
        ("media_platform.xhs.core", "XiaoHongShuCrawler"),
    ],
)
def test_close_is_safe_before_browser_context_is_created(module_name, crawler_name):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module(module_name)
    crawler = getattr(module, crawler_name)()

    asyncio.run(crawler.close())
