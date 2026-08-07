import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from mcp_server import bettafish_async_jobs


class TestAsyncJobReportPathIsolation(unittest.TestCase):
    def test_write_json_retries_transient_permission_error(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "job.json"
            payload = {"job_id": "job_a", "status": "running"}
            replace_calls = {"count": 0}

            original_replace = bettafish_async_jobs.os.replace

            def flaky_replace(src, dst):
                replace_calls["count"] += 1
                if replace_calls["count"] == 1:
                    raise PermissionError(5, "Access is denied")
                return original_replace(src, dst)

            with mock.patch("mcp_server.bettafish_async_jobs.os.replace", side_effect=flaky_replace):
                with mock.patch("mcp_server.bettafish_async_jobs.time.sleep") as sleep_mock:
                    bettafish_async_jobs._write_json(path, payload)

            self.assertEqual(replace_calls["count"], 2)
            sleep_mock.assert_called_once()
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), payload)

    def test_running_job_does_not_claim_shared_report(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            job_dir = root / ".mcp_jobs"
            reports_dir = root / "reports"
            job_dir.mkdir(parents=True, exist_ok=True)
            reports_dir.mkdir(parents=True, exist_ok=True)

            shared_report = reports_dir / "deep_search_report_other_job.md"
            shared_report.write_text("other job report", encoding="utf-8")

            job_payload = {
                "job_id": "job_a",
                "status": "running",
                "created_at": "2026-08-05T00:00:00Z",
                "started_at": "2026-08-05T00:00:01Z",
                "completed_at": None,
                "heartbeat_at": "2026-08-05T00:00:02Z",
                "phase": "researching",
                "status_detail": "running",
                "progress": 10,
                "engine": "media",
                "query": "test",
                "save_report": True,
                "timeout_sec": 1200,
                "project_root": str(root),
                "report_dirs": ["reports"],
                "before_report_paths": [],
                "report_path": None,
                "partial_report_path": None,
                "result_preview": None,
                "error": None,
                "stdout_log": "",
                "stderr_log": "",
            }
            (job_dir / "job_a.json").write_text(
                json.dumps(job_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            status = bettafish_async_jobs.get_job_status(
                root,
                "job_a",
                include_logs=False,
            )

            self.assertIsNone(
                status.get("partial_report_path"),
                "running jobs must not claim a report file created by another concurrent job",
            )

    def test_execute_engine_sync_cleans_progress_file_without_missing_ok_support(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)

            class FakeProc:
                args = ["python", "-c", "pass"]
                returncode = 0

                def poll(self):
                    return 0

                def wait(self):
                    return 0

                def kill(self):
                    return 0

            original_unlink = Path.unlink

            def legacy_unlink(path_self, *args, **kwargs):
                if "missing_ok" in kwargs:
                    raise TypeError("unlink() got an unexpected keyword argument 'missing_ok'")
                return original_unlink(path_self, *args, **kwargs)

            with mock.patch("mcp_server.bettafish_async_jobs.subprocess.Popen", return_value=FakeProc()):
                with mock.patch("pathlib.Path.unlink", new=legacy_unlink):
                    result = bettafish_async_jobs.execute_engine_sync(
                        project_root=root,
                        engine_command=[sys.executable],
                        report_dirs=["reports"],
                        engine="query",
                        query="compat cleanup test",
                        save_report=False,
                        timeout_sec=5,
                    )

            self.assertEqual(result["returncode"], 0)


if __name__ == "__main__":
    unittest.main()
