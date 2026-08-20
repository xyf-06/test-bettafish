import os
import subprocess
import sys

import pytest

from mcp_server.windows_job_object import WindowsJobObjectManager


class Backend:
    def __init__(self):
        self.created = []
        self.configured = []
        self.assigned = []
        self.closed = []

    def create_kill_on_close_job(self, name):
        self.created.append(name)
        return f"handle:{name}"

    def assign_pid(self, handle, pid):
        self.assigned.append((handle, pid))

    def close(self, handle):
        self.closed.append(handle)


def test_one_windows_job_object_is_reused_per_crawl_and_closed_explicitly():
    backend = Backend()
    manager = WindowsJobObjectManager(backend=backend)

    manager.assign("crawl-1", 101)
    manager.assign("crawl-1", 102)
    manager.close("crawl-1")

    assert backend.created == ["BettaFish-crawl-1"]
    assert backend.assigned == [
        ("handle:BettaFish-crawl-1", 101),
        ("handle:BettaFish-crawl-1", 102),
    ]
    assert backend.closed == ["handle:BettaFish-crawl-1"]


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object smoke test")
def test_real_windows_job_object_kills_only_assigned_child_on_close():
    try:
        manager = WindowsJobObjectManager()
    except ImportError:
        pytest.skip("pywin32 is not installed")

    child = subprocess.Popen(
        [sys.executable, "-c", "import sys,time; time.sleep(30); sys.exit(73)"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        manager.assign("smoke-owned-child", child.pid)
        assert child.poll() is None
        assert manager.close("smoke-owned-child") is True
        assert child.wait(timeout=5) != 73
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
