# BettaFish Async Job Isolation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make BettaFish async job state persistence race-free and ensure every completed job can expose only the report explicitly published by its own engine process.

**Architecture:** The launcher writes the queued record before spawning, then the worker becomes the sole runtime-state writer and publishes its own PID. State replacement uses a unique same-directory temporary file with bounded retry, while status polling only projects persisted state and process liveness. Query, Media, and Insight agents publish `last_report_path`; the worker validates that exact path and never selects reports by directory recency.

**Tech Stack:** Python 3, standard library (`pathlib`, `tempfile`, `ctypes`, `unittest`, `unittest.mock`, `concurrent.futures`), pytest as the test runner, Windows atomic file replacement.

---

## File Map

- Modify `mcp_server/bettafish_async_jobs.py`: atomic state persistence, worker ownership, process-liveness projection, report-path validation, and removal of async recency fallback.
- Modify `QueryEngine/agent.py`: initialize and publish `last_report_path` after a successful save.
- Modify `MediaEngine/agent.py`: initialize and publish `last_report_path` after a successful save.
- Verify `InsightEngine/agent.py`: retain its existing `last_report_path` publication contract; do not overwrite unrelated in-progress edits.
- Modify `tests/test_async_job_report_paths.py`: focused regressions for concurrent writes, single-writer state, read-only polling, dead workers, and report isolation.
- Create `tests/test_agent_report_paths.py`: focused contract tests for Query, Media, and Insight report publication.

### Task 1: Make State Replacement Collision-Free and Observable

**Files:**
- Modify: `mcp_server/bettafish_async_jobs.py:27-95`
- Modify: `mcp_server/bettafish_async_jobs.py:531`
- Modify: `tests/test_async_job_report_paths.py`

- [ ] **Step 1: Add imports and failing concurrent-write tests**

Add these imports to `tests/test_async_job_report_paths.py`:

```python
import io
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from unittest import mock
```

Add this test class below the existing test class:

```python
class TestAtomicJobStateWrites(unittest.TestCase):
    def test_concurrent_writers_use_distinct_temporary_files(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            job_path = Path(tmp_dir) / "job.json"
            replace_barrier = threading.Barrier(2)
            source_paths = []
            source_lock = threading.Lock()
            real_replace = os.replace

            def synchronized_replace(source, destination):
                with source_lock:
                    source_paths.append(source)
                replace_barrier.wait(timeout=5)
                real_replace(source, destination)

            with mock.patch.object(
                bettafish_async_jobs.os,
                "replace",
                side_effect=synchronized_replace,
            ):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    futures = [
                        executor.submit(
                            bettafish_async_jobs._write_json,
                            job_path,
                            {"writer": writer},
                        )
                        for writer in (1, 2)
                    ]
                    for future in futures:
                        future.result(timeout=5)

            self.assertEqual(len(set(source_paths)), 2)
            self.assertIn(
                json.loads(job_path.read_text(encoding="utf-8"))["writer"],
                (1, 2),
            )

    def test_transient_replace_failure_is_retried(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            job_path = Path(tmp_dir) / "job.json"
            real_replace = os.replace
            attempts = 0

            def flaky_replace(source, destination):
                nonlocal attempts
                attempts += 1
                if attempts < 3:
                    raise PermissionError("file is temporarily busy")
                real_replace(source, destination)

            with mock.patch.object(
                bettafish_async_jobs.os,
                "replace",
                side_effect=flaky_replace,
            ), mock.patch.object(bettafish_async_jobs.time, "sleep"):
                bettafish_async_jobs._write_json(job_path, {"status": "completed"})

            self.assertEqual(attempts, 3)
            self.assertEqual(
                json.loads(job_path.read_text(encoding="utf-8"))["status"],
                "completed",
            )

    def test_terminal_persistence_failure_is_logged_and_reraised(self):
        stderr = io.StringIO()
        failure = bettafish_async_jobs.JobStatePersistenceError("replace failed")

        with mock.patch.object(
            bettafish_async_jobs,
            "_write_json",
            side_effect=failure,
        ), redirect_stderr(stderr):
            with self.assertRaises(bettafish_async_jobs.JobStatePersistenceError):
                bettafish_async_jobs._persist_terminal_state(
                    Path("job.json"),
                    {"job_id": "job_a", "status": "failed"},
                )

        self.assertIn("job_a", stderr.getvalue())
        self.assertIn("terminal", stderr.getvalue().lower())
```

- [ ] **Step 2: Run the tests and confirm RED**

Run:

```powershell
python -m pytest tests/test_async_job_report_paths.py::TestAtomicJobStateWrites -v
```

Expected: FAIL. The old writer shares `job.json.tmp`, does not retry `PermissionError`, and has no `JobStatePersistenceError` or `_persist_terminal_state`.

- [ ] **Step 3: Implement unique temporary files and bounded retry**

Add these definitions after the module constants in `mcp_server/bettafish_async_jobs.py`:

```python
STATE_WRITE_ATTEMPTS = 5
STATE_WRITE_RETRY_BASE_SEC = 0.02
TRANSIENT_WINDOWS_WRITE_ERRORS = {5, 32}


class JobStatePersistenceError(RuntimeError):
    """Raised when a job-state file cannot be atomically replaced."""
```

Replace `_write_json()` and add the terminal wrapper:

```python
def _is_transient_write_error(exc: OSError) -> bool:
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in TRANSIENT_WINDOWS_WRITE_ERRORS


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.{os.getpid()}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, default=str)
            handle.flush()
            os.fsync(handle.fileno())

        for attempt in range(1, STATE_WRITE_ATTEMPTS + 1):
            try:
                os.replace(str(tmp_path), str(path))
                return
            except OSError as exc:
                if not _is_transient_write_error(exc):
                    raise
                if attempt == STATE_WRITE_ATTEMPTS:
                    raise JobStatePersistenceError(
                        f"Unable to replace job state {path} after {attempt} attempts"
                    ) from exc
                print(
                    f"Retrying job-state replacement for {path} "
                    f"after transient error (attempt {attempt}/{STATE_WRITE_ATTEMPTS})",
                    file=sys.stderr,
                )
                time.sleep(STATE_WRITE_RETRY_BASE_SEC * (2 ** (attempt - 1)))
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _persist_terminal_state(path: Path, payload: Dict[str, Any]) -> None:
    try:
        _write_json(path, payload)
    except Exception:
        print(
            f"Failed to persist terminal state for job {payload.get('job_id', '<unknown>')}",
            file=sys.stderr,
        )
        raise
```

Replace the final `_write_json(job_path, payload)` in `run_job_from_file()` with:

```python
    _persist_terminal_state(job_path, payload)
```

- [ ] **Step 4: Run the focused tests and confirm GREEN**

Run:

```powershell
python -m pytest tests/test_async_job_report_paths.py::TestAtomicJobStateWrites -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit the atomic writer**

```powershell
git add -- mcp_server/bettafish_async_jobs.py tests/test_async_job_report_paths.py
git -c user.name='666ghj' -c user.email='670939375@qq.com' commit -m "fix: make async job state writes atomic"
```

### Task 2: Enforce One Runtime Writer and Read-Only Status Polling

**Files:**
- Modify: `mcp_server/bettafish_async_jobs.py:380-449`
- Modify: `mcp_server/bettafish_async_jobs.py:454-610`
- Modify: `tests/test_async_job_report_paths.py`

- [ ] **Step 1: Add failing tests for launcher ownership, read-only polling, and dead workers**

Add these helpers and tests to `tests/test_async_job_report_paths.py`:

```python
def _base_job_payload(root: Path, **overrides):
    payload = {
        "job_id": "job_a",
        "status": "running",
        "created_at": "2026-08-05T00:00:00Z",
        "started_at": "2026-08-05T00:00:01Z",
        "completed_at": None,
        "heartbeat_at": "2026-08-05T00:00:02Z",
        "phase": "researching",
        "status_detail": "running",
        "progress": 10,
        "engine": "query",
        "query": "test",
        "save_report": True,
        "timeout_sec": 1200,
        "project_root": str(root),
        "report_dirs": ["reports"],
        "engine_command": [sys.executable],
        "before_report_paths": [],
        "report_path": None,
        "partial_report_path": None,
        "result_preview": None,
        "error": None,
        "worker_pid": None,
        "stdout_log": "",
        "stderr_log": "",
    }
    payload.update(overrides)
    return payload


def _write_job_fixture(root: Path, payload):
    job_dir = root / ".mcp_jobs"
    job_dir.mkdir(parents=True, exist_ok=True)
    job_path = job_dir / f"{payload['job_id']}.json"
    job_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return job_path


class TestAsyncJobStateOwnership(unittest.TestCase):
    def test_launcher_does_not_write_state_after_worker_is_spawned(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            writes = []
            fake_process = mock.Mock(pid=4321)

            with mock.patch.object(
                bettafish_async_jobs,
                "_write_json",
                side_effect=lambda path, payload: writes.append(dict(payload)),
            ), mock.patch.object(
                bettafish_async_jobs,
                "_list_reports",
                return_value=[],
            ), mock.patch.object(
                bettafish_async_jobs.subprocess,
                "Popen",
                return_value=fake_process,
            ):
                result = bettafish_async_jobs.start_engine_job(
                    project_root=root,
                    report_dirs=["reports"],
                    engine_command=[sys.executable],
                    engine="query",
                    query="test",
                )

            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0]["status"], "queued")
            self.assertEqual(result["worker_pid"], 4321)

    def test_status_polling_does_not_modify_job_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            report_dir = root / "reports"
            report_dir.mkdir()
            report_path = report_dir / "owned.md"
            report_path.write_text("report", encoding="utf-8")
            payload = _base_job_payload(
                root,
                partial_report_path="reports/owned.md",
            )
            job_path = _write_job_fixture(root, payload)
            fixed_time_ns = 1_700_000_000_000_000_000
            os.utime(job_path, ns=(fixed_time_ns, fixed_time_ns))
            before = job_path.read_bytes()

            bettafish_async_jobs.get_job_status(root, "job_a", include_logs=False)

            self.assertEqual(job_path.read_bytes(), before)
            self.assertEqual(job_path.stat().st_mtime_ns, fixed_time_ns)

    def test_dead_worker_is_projected_as_failed_without_rewriting_state(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            payload = _base_job_payload(root, worker_pid=987654)
            job_path = _write_job_fixture(root, payload)
            before = job_path.read_bytes()

            with mock.patch.object(
                bettafish_async_jobs,
                "_is_process_alive",
                return_value=False,
                create=True,
            ):
                status = bettafish_async_jobs.get_job_status(
                    root,
                    "job_a",
                    include_logs=False,
                )

            self.assertEqual(status["status"], "failed")
            self.assertEqual(status["status_detail"], "worker_exited")
            self.assertEqual(status["error"]["type"], "WorkerExited")
            self.assertEqual(job_path.read_bytes(), before)

    def test_worker_records_its_own_pid_when_it_starts(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            payload = _base_job_payload(root, status="queued")
            job_path = _write_job_fixture(root, payload)
            writes = []

            def capture_write(path, current):
                writes.append(dict(current))

            with mock.patch.object(
                bettafish_async_jobs,
                "_write_json",
                side_effect=capture_write,
            ), mock.patch.object(
                bettafish_async_jobs,
                "_persist_terminal_state",
                side_effect=capture_write,
            ), mock.patch.object(
                bettafish_async_jobs,
                "execute_engine_sync",
                side_effect=RuntimeError("stop after startup"),
            ):
                bettafish_async_jobs.run_job_from_file(str(job_path))

            self.assertEqual(writes[0]["status"], "running")
            self.assertEqual(writes[0]["worker_pid"], os.getpid())
```

- [ ] **Step 2: Run the tests and confirm RED**

Run:

```powershell
python -m pytest tests/test_async_job_report_paths.py::TestAsyncJobStateOwnership -v
```

Expected: FAIL. The launcher currently writes twice, polling mutates the record, dead workers remain running, and the worker preserves the launcher's PID value.

- [ ] **Step 3: Implement conservative process-liveness detection**

Add this helper before `get_job_status()` in `mcp_server/bettafish_async_jobs.py`:

```python
def _is_process_alive(pid: Optional[int]) -> Optional[bool]:
    if pid is None:
        return None
    try:
        normalized_pid = int(pid)
    except (TypeError, ValueError):
        return None
    if normalized_pid <= 0:
        return False

    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        error_invalid_parameter = 87
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(
            process_query_limited_information,
            False,
            normalized_pid,
        )
        if not handle:
            return False if ctypes.get_last_error() == error_invalid_parameter else None
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return None
            return exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(normalized_pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return None
    return True
```

- [ ] **Step 4: Transfer runtime write ownership from launcher to worker**

In `start_engine_job()`, delete the post-`Popen` state mutation and write:

```python
    # Delete these two lines:
    # payload["worker_pid"] = proc.pid
    # _write_json(job_path, payload)
```

Return `proc.pid` directly:

```python
        "worker_pid": proc.pid,
```

At the start of `run_job_from_file()`, include the worker's actual PID in its first transition:

```python
    payload["status"] = "running"
    payload["worker_pid"] = os.getpid()
    payload["started_at"] = _now_iso()
```

- [ ] **Step 5: Replace status polling with a read-only projection**

Replace `get_job_status()` with:

```python
def get_job_status(
    project_root: Path,
    job_id: str,
    include_logs: bool = True,
    log_chars: int = 4000,
) -> Dict[str, Any]:
    project_root = project_root.resolve()
    job_path = _job_file(project_root, job_id)
    if not job_path.is_file():
        raise FileNotFoundError(f"Job not found: {job_id}")

    payload = _read_json(job_path)
    projected = dict(payload)
    if payload.get("status") not in {"completed", "failed"}:
        worker_pid = payload.get("worker_pid")
        if worker_pid is not None and _is_process_alive(worker_pid) is False:
            projected.update(
                {
                    "status": "failed",
                    "phase": "failed",
                    "status_detail": "worker_exited",
                    "error": {
                        "type": "WorkerExited",
                        "message": (
                            f"Worker process {worker_pid} exited before "
                            "persisting a terminal job state."
                        ),
                        "traceback": "",
                    },
                }
            )

    result = {
        "job_id": projected.get("job_id"),
        "status": projected.get("status"),
        "created_at": projected.get("created_at"),
        "started_at": projected.get("started_at"),
        "completed_at": projected.get("completed_at"),
        "heartbeat_at": projected.get("heartbeat_at"),
        "phase": projected.get("phase"),
        "status_detail": projected.get("status_detail"),
        "progress": projected.get("progress"),
        "engine": projected.get("engine"),
        "query": projected.get("query"),
        "save_report": projected.get("save_report"),
        "timeout_sec": projected.get("timeout_sec"),
        "worker_pid": projected.get("worker_pid"),
        "report_path": projected.get("report_path"),
        "partial_report_path": projected.get("partial_report_path"),
        "result_preview": projected.get("result_preview"),
        "error": projected.get("error"),
    }
    if include_logs:
        result["stdout_tail"] = _tail_text(payload.get("stdout_log", ""), max_chars=log_chars)
        result["stderr_tail"] = _tail_text(payload.get("stderr_log", ""), max_chars=log_chars)
    return result
```

Delete `_last_observed_report_size` and `_stable_report_size_polls` from newly created job payloads. Delete `_report_size_info()` after confirming `rg -n "_report_size_info" mcp_server/bettafish_async_jobs.py` shows no caller.

- [ ] **Step 6: Run the focused state tests and confirm GREEN**

Run:

```powershell
python -m pytest tests/test_async_job_report_paths.py::TestAsyncJobStateOwnership -v
```

Expected: 4 passed.

- [ ] **Step 7: Commit the single-writer status model**

```powershell
git add -- mcp_server/bettafish_async_jobs.py tests/test_async_job_report_paths.py
git -c user.name='666ghj' -c user.email='670939375@qq.com' commit -m "fix: make async job status polling read-only"
```

### Task 3: Publish Exact Report Paths from All Engines

**Files:**
- Create: `tests/test_agent_report_paths.py`
- Modify: `QueryEngine/agent.py:50-55,426-447`
- Modify: `MediaEngine/agent.py:45-50,392-413`
- Verify: `InsightEngine/agent.py:53-56,812-829`

- [ ] **Step 1: Create failing engine contract tests**

Create `tests/test_agent_report_paths.py` with:

```python
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from InsightEngine import agent as insight_module
from MediaEngine import agent as media_module
from QueryEngine import agent as query_module


class TestAgentReportPathContract(unittest.TestCase):
    def test_agents_initialize_last_report_path_to_none(self):
        fake_llm = SimpleNamespace(get_model_info=lambda: "test-model")
        cases = [
            (
                query_module,
                query_module.DeepSearchAgent,
                "TavilyNewsAgency",
                SimpleNamespace(OUTPUT_DIR="reports", TAVILY_API_KEY="test"),
            ),
            (
                media_module,
                media_module.DeepSearchAgent,
                "BochaMultimodalSearch",
                SimpleNamespace(
                    OUTPUT_DIR="reports",
                    BOCHA_API_KEY="test",
                    BOCHA_WEB_SEARCH_API_KEY="",
                ),
            ),
            (
                insight_module,
                insight_module.DeepSearchAgent,
                "MediaCrawlerDB",
                SimpleNamespace(OUTPUT_DIR="reports"),
            ),
        ]

        for module, agent_type, dependency_name, config in cases:
            with self.subTest(engine=module.__name__), mock.patch.object(
                agent_type,
                "_initialize_llm",
                return_value=fake_llm,
            ), mock.patch.object(
                agent_type,
                "_initialize_nodes",
            ), mock.patch.object(
                module,
                dependency_name,
            ), mock.patch.object(
                module,
                "State",
            ), mock.patch.object(module.os, "makedirs"):
                instance = agent_type(config=config)
                self.assertIsNone(instance.last_report_path)

    def test_save_report_publishes_exact_written_path(self):
        cases = [
            ("query", query_module.DeepSearchAgent),
            ("media", media_module.DeepSearchAgent),
            ("insight", insight_module.DeepSearchAgent),
        ]

        temp_parent = PROJECT_ROOT / ".mcp_jobs"
        temp_parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_parent) as tmp_dir:
            root = Path(tmp_dir)
            for engine_name, agent_type in cases:
                with self.subTest(engine=engine_name):
                    output_dir = root / engine_name
                    output_dir.mkdir()
                    instance = agent_type.__new__(agent_type)
                    instance.config = SimpleNamespace(
                        OUTPUT_DIR=str(output_dir),
                        SAVE_INTERMEDIATE_STATES=False,
                    )
                    instance.state = SimpleNamespace(query=f"{engine_name} report")
                    instance.last_report_path = None
                    if engine_name == "insight":
                        instance._emit_progress = mock.Mock()

                    instance._save_report(f"{engine_name} contents")

                    published_path = (PROJECT_ROOT / instance.last_report_path).resolve()
                    self.assertTrue(published_path.is_file())
                    self.assertEqual(published_path.parent, output_dir.resolve())
                    self.assertEqual(
                        published_path.read_text(encoding="utf-8"),
                        f"{engine_name} contents",
                    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the engine tests and confirm RED**

Run:

```powershell
python -m pytest tests/test_agent_report_paths.py -v
```

Expected: Query and Media cases FAIL because their instances do not initialize or publish `last_report_path`; Insight cases pass.

- [ ] **Step 3: Add the Query engine path contract**

Immediately after `self.state = State()` in `QueryEngine/agent.py`, add:

```python
        self.last_report_path: Optional[str] = None
```

Immediately after the report file's `with open(...)` block in `_save_report()`, add:

```python
        self.last_report_path = os.path.relpath(filepath, os.getcwd()).replace("\\", "/")
```

- [ ] **Step 4: Add the Media engine path contract**

Immediately after `self.state = State()` in `MediaEngine/agent.py`, add:

```python
        self.last_report_path: Optional[str] = None
```

Immediately after the report file's `with open(...)` block in `_save_report()`, add:

```python
        self.last_report_path = os.path.relpath(filepath, os.getcwd()).replace("\\", "/")
```

Do not change `InsightEngine/agent.py`: it already initializes `last_report_path`, assigns it after the file write, and emits the same path in progress.

- [ ] **Step 5: Run the engine tests and confirm GREEN**

Run:

```powershell
python -m pytest tests/test_agent_report_paths.py -v
```

Expected: 2 passed with all three subcases green.

- [ ] **Step 6: Commit only the engine contract changes and test**

```powershell
git add -- MediaEngine/agent.py tests/test_agent_report_paths.py
@'
diff --git a/QueryEngine/agent.py b/QueryEngine/agent.py
--- a/QueryEngine/agent.py
+++ b/QueryEngine/agent.py
@@ -50,0 +51 @@
+        self.last_report_path: Optional[str] = None
@@ -438,0 +440,2 @@
+
+        self.last_report_path = os.path.relpath(filepath, os.getcwd()).replace("\\", "/")
'@ | git apply --cached --unidiff-zero -
git diff --cached -- QueryEngine/agent.py
git -c user.name='666ghj' -c user.email='670939375@qq.com' commit -m "fix: publish engine report paths"
```

The zero-context index patch stages only the two new Query report-path lines; it deliberately leaves the pre-existing unstaged whitespace edit in that file untouched. Before committing, run `git diff --cached --name-only` and verify that `InsightEngine/agent.py` and unrelated existing edits are not staged.

### Task 4: Reject Unowned Reports and Remove Async Directory Fallback

**Files:**
- Modify: `mcp_server/bettafish_async_jobs.py:240-260`
- Modify: `mcp_server/bettafish_async_jobs.py:343-375`
- Modify: `mcp_server/bettafish_async_jobs.py:473-511`
- Modify: `tests/test_async_job_report_paths.py`

- [ ] **Step 1: Add failing worker ownership tests**

Add this test class to `tests/test_async_job_report_paths.py`:

```python
class TestAsyncReportOwnership(unittest.TestCase):
    def _run_worker_with_result(self, root: Path, reported_report_path):
        payload = _base_job_payload(root, status="queued")
        job_path = _write_job_fixture(root, payload)
        writes = []

        def capture_terminal(path, current):
            writes.append(json.loads(json.dumps(current)))

        engine_result = {
            "reported_report_path": reported_report_path,
            "returncode": 0,
            "reports_after_run": [],
        }
        with mock.patch.object(
            bettafish_async_jobs,
            "_write_json",
        ), mock.patch.object(
            bettafish_async_jobs,
            "_persist_terminal_state",
            side_effect=capture_terminal,
        ), mock.patch.object(
            bettafish_async_jobs,
            "execute_engine_sync",
            return_value=engine_result,
        ):
            bettafish_async_jobs.run_job_from_file(str(job_path))

        return writes[-1]

    def test_worker_uses_explicit_report_even_when_another_report_is_newer(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            reports = root / "reports"
            reports.mkdir()
            own_report = reports / "own.md"
            own_report.write_text("owned", encoding="utf-8")
            other_report = reports / "other.md"
            other_report.write_text("other", encoding="utf-8")

            terminal = self._run_worker_with_result(root, "reports/own.md")

            self.assertEqual(terminal["status"], "completed")
            self.assertEqual(terminal["report_path"], "reports/own.md")
            self.assertEqual(terminal["result_preview"], "owned")

    def test_missing_explicit_report_fails_instead_of_claiming_shared_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            reports = root / "reports"
            reports.mkdir()
            (reports / "other.md").write_text("other", encoding="utf-8")

            terminal = self._run_worker_with_result(root, None)

            self.assertEqual(terminal["status"], "failed")
            self.assertEqual(terminal["error"]["type"], "RuntimeError")
            self.assertIn("explicit report path", terminal["error"]["message"])
            self.assertIsNone(terminal["report_path"])

    def test_report_path_outside_configured_directories_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "reports").mkdir()
            outside = root.parent / "outside.md"
            outside.write_text("outside", encoding="utf-8")
            try:
                terminal = self._run_worker_with_result(root, "../outside.md")
            finally:
                outside.unlink(missing_ok=True)

            self.assertEqual(terminal["status"], "failed")
            self.assertEqual(terminal["error"]["type"], "ValueError")
            self.assertIn("configured report directories", terminal["error"]["message"])

    def test_save_report_false_allows_no_report_path(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "reports").mkdir()
            payload = _base_job_payload(root, status="queued", save_report=False)
            job_path = _write_job_fixture(root, payload)
            terminal_writes = []

            with mock.patch.object(
                bettafish_async_jobs,
                "_write_json",
            ), mock.patch.object(
                bettafish_async_jobs,
                "_persist_terminal_state",
                side_effect=lambda path, current: terminal_writes.append(dict(current)),
            ), mock.patch.object(
                bettafish_async_jobs,
                "execute_engine_sync",
                return_value={
                    "reported_report_path": None,
                    "returncode": 0,
                    "reports_after_run": [],
                },
            ):
                bettafish_async_jobs.run_job_from_file(str(job_path))

            self.assertEqual(terminal_writes[-1]["status"], "completed")
            self.assertIsNone(terminal_writes[-1]["report_path"])
```

- [ ] **Step 2: Run the ownership tests and confirm RED**

Run:

```powershell
python -m pytest tests/test_async_job_report_paths.py::TestAsyncReportOwnership -v
```

Expected: the missing-path test FAILS because the current worker claims `reports/other.md`, and the escaping-path test does not produce the required containment error.

- [ ] **Step 3: Add an explicit report-path validator**

Replace `_find_new_report_path()`, `_resolve_report_path()`, and `_report_size_info()` with:

```python
def _is_path_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
    except ValueError:
        return False
    return True


def _validate_report_path(
    project_root: Path,
    report_dirs: List[str],
    report_path: str,
) -> str:
    raw_path = Path(report_path)
    candidate = (
        raw_path.resolve()
        if raw_path.is_absolute()
        else (project_root / raw_path).resolve()
    )
    normalized_root = project_root.resolve()
    allowed_roots = [(normalized_root / directory).resolve() for directory in report_dirs]

    if not _is_path_within(candidate, normalized_root) or not any(
        _is_path_within(candidate, allowed_root) for allowed_root in allowed_roots
    ):
        raise ValueError(
            f"Reported path is outside configured report directories: {report_path}"
        )
    if not candidate.is_file():
        raise FileNotFoundError(f"Reported report file does not exist: {report_path}")
    return candidate.relative_to(normalized_root).as_posix()
```

- [ ] **Step 4: Validate progress paths before publishing partial ownership**

In `execute_engine_sync()`, replace the direct use of `progress_report_path` with:

```python
                progress_report_path = _extract_report_path_from_progress(progress_patch)
                if progress_report_path:
                    try:
                        progress_report_path = _validate_report_path(
                            project_root,
                            report_dirs,
                            progress_report_path,
                        )
                    except (FileNotFoundError, ValueError):
                        progress_report_path = None
```

Keep the existing `if progress_report_path:` patch construction after this validation.

- [ ] **Step 5: Require the worker's explicit final path**

Replace the report selection block in `run_job_from_file()` with:

```python
        reported_report_path = result.get("reported_report_path")
        if reported_report_path:
            report_path = _validate_report_path(
                project_root,
                report_dirs,
                reported_report_path,
            )
        elif payload["save_report"]:
            raise RuntimeError(
                "Engine completed without publishing an explicit report path."
            )
        else:
            report_path = None
```

Keep the existing terminal payload population and preview read, using only this validated `report_path`. Run:

```powershell
rg -n "_find_new_report_path|_resolve_report_path|_report_size_info" mcp_server/bettafish_async_jobs.py
```

Expected: no matches.

- [ ] **Step 6: Run the ownership tests and confirm GREEN**

Run:

```powershell
python -m pytest tests/test_async_job_report_paths.py::TestAsyncReportOwnership -v
```

Expected: 4 passed.

- [ ] **Step 7: Commit strict report ownership**

```powershell
git add -- mcp_server/bettafish_async_jobs.py tests/test_async_job_report_paths.py
git -c user.name='666ghj' -c user.email='670939375@qq.com' commit -m "fix: isolate async job report ownership"
```

### Task 5: Run Regression and Integrity Verification

**Files:**
- Verify: `mcp_server/bettafish_async_jobs.py`
- Verify: `QueryEngine/agent.py`
- Verify: `MediaEngine/agent.py`
- Verify: `InsightEngine/agent.py`
- Verify: `tests/test_async_job_report_paths.py`
- Verify: `tests/test_agent_report_paths.py`

- [ ] **Step 1: Run all focused async-job tests**

```powershell
python -m pytest tests/test_async_job_report_paths.py tests/test_agent_report_paths.py -v
```

Expected: all focused tests pass with no warnings or errors.

- [ ] **Step 2: Run the existing repository test suite**

```powershell
python -m pytest tests -v
```

Expected: all collected tests pass. If an unrelated pre-existing failure appears, record the exact test and traceback without modifying unrelated production files.

- [ ] **Step 3: Verify syntax and whitespace integrity**

```powershell
python -m compileall -q mcp_server QueryEngine MediaEngine InsightEngine tests
git diff --check
```

Expected: both commands exit 0 with no output.

- [ ] **Step 4: Verify no async recency fallback or polling write remains**

```powershell
rg -n "_find_new_report_path|_resolve_report_path|_report_size_info|_stable_report_size_polls|_last_observed_report_size" mcp_server/bettafish_async_jobs.py
```

Expected: no matches.

Inspect `get_job_status()` and confirm it contains no `_write_json` or `_persist_terminal_state` call:

```powershell
python -c "import inspect; from mcp_server.bettafish_async_jobs import get_job_status; source=inspect.getsource(get_job_status); assert '_write_json' not in source and '_persist_terminal_state' not in source"
```

Expected: exit 0 with no output.

- [ ] **Step 5: Review the final diff without staging unrelated work**

```powershell
git status --short
git log -5 --oneline
git diff HEAD~4..HEAD -- mcp_server/bettafish_async_jobs.py QueryEngine/agent.py MediaEngine/agent.py tests/test_async_job_report_paths.py tests/test_agent_report_paths.py
```

Expected: the four fix commits contain only the scoped files. Existing unrelated modified and untracked files remain untouched.
