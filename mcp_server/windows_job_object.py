"""Windows Job Object support for owned structured crawl processes."""

from __future__ import annotations

import re
from threading import Lock


class PyWin32JobBackend:
    def __init__(self):
        import win32api
        import win32con
        import win32job

        self.win32api = win32api
        self.win32con = win32con
        self.win32job = win32job

    def create_kill_on_close_job(self, name: str):
        handle = self.win32job.CreateJobObject(None, name)
        info = self.win32job.QueryInformationJobObject(
            handle, self.win32job.JobObjectExtendedLimitInformation
        )
        info["BasicLimitInformation"]["LimitFlags"] |= (
            self.win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        self.win32job.SetInformationJobObject(
            handle,
            self.win32job.JobObjectExtendedLimitInformation,
            info,
        )
        return handle

    def assign_pid(self, handle, pid: int) -> None:
        process = self.win32api.OpenProcess(
            self.win32con.PROCESS_SET_QUOTA | self.win32con.PROCESS_TERMINATE,
            False,
            int(pid),
        )
        try:
            self.win32job.AssignProcessToJobObject(handle, process)
        finally:
            process.Close()

    @staticmethod
    def close(handle) -> None:
        handle.Close()


class WindowsJobObjectManager:
    def __init__(self, *, backend=None):
        self.backend = backend or PyWin32JobBackend()
        self._handles = {}
        self._lock = Lock()

    def assign(self, crawl_id: str, pid: int) -> None:
        with self._lock:
            handle = self._handles.get(crawl_id)
            if handle is None:
                safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(crawl_id))[:80]
                handle = self.backend.create_kill_on_close_job(f"BettaFish-{safe_id}")
                self._handles[crawl_id] = handle
            self.backend.assign_pid(handle, int(pid))

    def close(self, crawl_id: str) -> bool:
        with self._lock:
            handle = self._handles.pop(crawl_id, None)
        if handle is None:
            return False
        self.backend.close(handle)
        return True
