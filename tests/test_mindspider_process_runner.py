import subprocess
from pathlib import Path

import pytest

from mcp_server.mindspider_executor import MindSpiderCommand
from mcp_server.mindspider_process_runner import MindSpiderProcessRunner
from mcp_server.process_supervisor import ProcessIdentity


class FakeProcess:
    def __init__(self, pid=321, return_code=0, timeout=False):
        self.pid = pid
        self.return_code = return_code
        self.timeout = timeout
        self.killed = False

    def wait(self, timeout=None):
        if self.timeout:
            raise subprocess.TimeoutExpired(["crawler"], timeout)
        return self.return_code

    def kill(self):
        self.killed = True


class RecordingPopenFactory:
    def __init__(self, process):
        self.process = process
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return self.process


class StaticInspector:
    def __init__(self, identity):
        self.identity = identity

    def inspect(self, pid):
        return self.identity if pid == self.identity.pid else None


class RecordingSupervisor:
    def __init__(self):
        self.registered = []
        self.cancelled = []

    def register(self, crawl_id, platform, identity, ownership, process_role):
        self.registered.append((crawl_id, platform, identity, ownership, process_role))

    def cancel_crawl(self, crawl_id):
        self.cancelled.append(crawl_id)
        return {"terminated": [321], "borrowed": [], "mismatched": [], "failed": []}


class RecordingJobManager:
    def __init__(self):
        self.assigned = []

    def assign(self, crawl_id, pid):
        self.assigned.append((crawl_id, pid))


def _command(tmp_path, cookie="session=secret"):
    return MindSpiderCommand(
        python_executable=Path("python.exe"),
        media_crawler_root=tmp_path / "MediaCrawler",
        platform="wb",
        keywords=("Acme",),
        login_type="cookie",
        save_data_option="db",
        max_notes=10,
        headless=True,
        get_comments=True,
        cookie=cookie,
        database_environment={"MINDSPIDER_DB_PASSWORD": "db-secret"},
    )


def test_runner_registers_owned_process_and_redacts_secrets_from_log(tmp_path):
    process = FakeProcess()
    popen = RecordingPopenFactory(process)
    identity = ProcessIdentity(321, "2026-08-12T10:00:00Z", "fingerprint")
    supervisor = RecordingSupervisor()
    runner = MindSpiderProcessRunner(
        supervisor,
        inspector=StaticInspector(identity),
        popen_factory=popen,
        logs_root=tmp_path / "logs",
        base_environment={"PATH": "safe-path"},
    )

    result = runner.run(_command(tmp_path), timeout_sec=60, crawl_id="crawl-1")

    assert result.return_code == 0
    assert supervisor.registered == [("crawl-1", "wb", identity, "owned", "crawler")]
    argv, kwargs = popen.calls[0]
    assert kwargs["cwd"] == str(tmp_path / "MediaCrawler")
    assert kwargs["env"]["PATH"] == "safe-path"
    assert kwargs["env"]["MINDSPIDER_DB_PASSWORD"] == "db-secret"
    assert "session=secret" in argv
    log_text = Path(result.log_path).read_text(encoding="utf-8")
    assert "session=secret" not in log_text
    assert "db-secret" not in log_text
    assert "<redacted>" in log_text


def test_runner_assigns_owned_process_to_platform_job_object(tmp_path):
    process = FakeProcess()
    manager = RecordingJobManager()
    runner = MindSpiderProcessRunner(
        RecordingSupervisor(),
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=RecordingPopenFactory(process),
        logs_root=tmp_path / "logs",
        base_environment={},
        job_manager=manager,
    )

    runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert manager.assigned == [("crawl-1", 321)]


def test_runner_timeout_cancels_only_the_registered_crawl(tmp_path):
    process = FakeProcess(timeout=True)
    supervisor = RecordingSupervisor()
    runner = MindSpiderProcessRunner(
        supervisor,
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=RecordingPopenFactory(process),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    with pytest.raises(subprocess.TimeoutExpired):
        runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert supervisor.cancelled == ["crawl-1"]


def test_runner_refuses_uninspectable_process_before_waiting(tmp_path):
    process = FakeProcess()
    supervisor = RecordingSupervisor()
    runner = MindSpiderProcessRunner(
        supervisor,
        inspector=StaticInspector(ProcessIdentity(999, "other", "other")),
        popen_factory=RecordingPopenFactory(process),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    with pytest.raises(RuntimeError, match="identity"):
        runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert supervisor.registered == []
    assert process.killed is True


def test_nonzero_exit_returns_bounded_log_tail_without_secrets(tmp_path):
    process = FakeProcess(return_code=4)
    supervisor = RecordingSupervisor()
    runner = MindSpiderProcessRunner(
        supervisor,
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=RecordingPopenFactory(process),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    result = runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert result.return_code == 4
    assert len(result.error or "") <= 4000
    assert "session=secret" not in (result.error or "")
