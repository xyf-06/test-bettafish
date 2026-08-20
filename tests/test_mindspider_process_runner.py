import json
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


class OutcomeWritingPopenFactory(RecordingPopenFactory):
    def __init__(self, process, outcome):
        super().__init__(process)
        self.outcome = outcome

    def __call__(self, argv, **kwargs):
        outcome_path = Path(kwargs["env"]["MINDSPIDER_OUTCOME_PATH"])
        outcome_path.write_text(json.dumps(self.outcome), encoding="utf-8")
        return super().__call__(argv, **kwargs)


class LogWritingPopenFactory(RecordingPopenFactory):
    def __init__(self, process, text):
        super().__init__(process)
        self.text = text

    def __call__(self, argv, **kwargs):
        kwargs["stdout"].write(self.text)
        kwargs["stdout"].flush()
        return super().__call__(argv, **kwargs)


class StaticInspector:
    def __init__(self, identity):
        self.identity = identity

    def inspect(self, pid):
        return self.identity if pid == self.identity.pid else None


class RecordingSupervisor:
    def __init__(self):
        self.registered = []
        self.cancelled = []
        self.exited = []

    def register(self, crawl_id, platform, identity, ownership, process_role):
        self.registered.append((crawl_id, platform, identity, ownership, process_role))

    def cancel_crawl(self, crawl_id):
        self.cancelled.append(crawl_id)
        return {"terminated": [321], "borrowed": [], "mismatched": [], "failed": []}

    def mark_exited(self, crawl_id, platform, pid):
        self.exited.append((crawl_id, platform, pid))
        return True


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
    assert supervisor.exited == [("crawl-1", "wb", 321)]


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


def test_runner_reads_machine_readable_redacted_platform_outcome(tmp_path):
    outcome = {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": "failed",
        "fetch_source": "browser",
        "response_class": "PLATFORM_API_SOFT_BLOCK",
        "error_code": "PLATFORM_API_SOFT_BLOCK",
        "probe_reason": "api_browser_disagreement",
    }
    runner = MindSpiderProcessRunner(
        RecordingSupervisor(),
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=OutcomeWritingPopenFactory(FakeProcess(return_code=4), outcome),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    result = runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert result.outcome == outcome
    _, options = runner.popen_factory.calls[0]
    assert "MINDSPIDER_OUTCOME_PATH" in options["env"]
    assert "MINDSPIDER_OUTCOME_PATH" not in " ".join(_command(tmp_path).argv())


def test_runner_rejects_outcome_with_unapproved_fields(tmp_path):
    outcome = {
        "version": 1,
        "fetch_state": "failed",
        "fetch_source": "none",
        "response_class": "PLATFORM_SCHEMA_CHANGED",
        "cookie": "secret",
    }
    runner = MindSpiderProcessRunner(
        RecordingSupervisor(),
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=OutcomeWritingPopenFactory(FakeProcess(return_code=4), outcome),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    result = runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert result.outcome is None


@pytest.mark.parametrize(
    ("return_code", "fetch_state"),
    [(4, "empty"), (0, "failed")],
)
def test_runner_rejects_outcome_that_conflicts_with_exit_code(
    tmp_path, return_code, fetch_state
):
    response_class = (
        "PLATFORM_BUSINESS_EMPTY"
        if fetch_state == "empty"
        else "PLATFORM_SCHEMA_CHANGED"
    )
    outcome = {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": fetch_state,
        "fetch_source": "api",
        "response_class": response_class,
        "error_code": None if fetch_state == "empty" else response_class,
        "probe_reason": (
            "api_browser_both_empty" if fetch_state == "empty" else "schema_changed"
        ),
    }
    runner = MindSpiderProcessRunner(
        RecordingSupervisor(),
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=OutcomeWritingPopenFactory(
            FakeProcess(return_code=return_code), outcome
        ),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    result = runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert result.outcome is None


@pytest.mark.parametrize(
    "changes",
    [
        {
            "response_class": "PLATFORM_SCHEMA_CHANGED",
            "error_code": "PLATFORM_SCHEMA_CHANGED",
            "probe_reason": "schema_changed",
        },
        {
            "login_state": "verification_required",
        },
        {
            "fetch_source": "none",
        },
    ],
    ids=("completed-schema", "completed-verification-login", "completed-no-source"),
)
def test_runner_rejects_semantically_inconsistent_outcome(tmp_path, changes):
    outcome = {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": "completed",
        "fetch_source": "api",
        "response_class": "success",
        "error_code": None,
        "probe_reason": "completed",
    }
    outcome.update(changes)
    runner = MindSpiderProcessRunner(
        RecordingSupervisor(),
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=OutcomeWritingPopenFactory(FakeProcess(return_code=0), outcome),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    result = runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert result.outcome is None


def test_nonzero_exit_never_returns_child_log_payload(tmp_path):
    secret_log = (
        "cookie=session-secret token=bearer-secret sign=signature-secret "
        "https://example.test/path?verify_uuid=verification-secret "
        'body={"user_content":"raw-secret"}'
    )
    runner = MindSpiderProcessRunner(
        RecordingSupervisor(),
        inspector=StaticInspector(ProcessIdentity(321, "2026-08-12T10:00:00Z", "fp")),
        popen_factory=LogWritingPopenFactory(FakeProcess(return_code=4), secret_log),
        logs_root=tmp_path / "logs",
        base_environment={},
    )

    result = runner.run(_command(tmp_path), timeout_sec=5, crawl_id="crawl-1")

    assert result.error == "MindSpider process failed"
    for secret in (
        "session-secret",
        "bearer-secret",
        "signature-secret",
        "verification-secret",
        "raw-secret",
    ):
        assert secret not in (result.error or "")
