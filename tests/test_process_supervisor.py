import sqlite3

from mcp_server.process_supervisor import ProcessIdentity, ProcessSupervisor


class FakeInspector:
    def __init__(self, identities=None):
        self.identities = identities or {}

    def inspect(self, pid):
        return self.identities.get(pid)


class RecordingTerminator:
    def __init__(self, failures=None):
        self.failures = failures or set()
        self.calls = []

    def terminate_tree(self, pid):
        self.calls.append(pid)
        return pid not in self.failures


def _identity(pid=101, *, started_at="2026-08-12T10:00:00Z", fingerprint="abc"):
    return ProcessIdentity(
        pid=pid,
        started_at=started_at,
        command_fingerprint=fingerprint,
        parent_pid=55,
    )


def test_borrowed_process_is_recorded_but_never_terminated(tmp_path):
    terminator = RecordingTerminator()
    supervisor = ProcessSupervisor.sqlite(
        tmp_path / "processes.sqlite3",
        inspector=FakeInspector({101: _identity()}),
        terminator=terminator,
    )
    supervisor.register(
        crawl_id="crawl-1",
        platform="wb",
        identity=_identity(),
        ownership="borrowed",
        process_role="cdp_browser",
    )

    result = supervisor.cancel_crawl("crawl-1")

    assert result == {"terminated": [], "borrowed": [101], "mismatched": [], "failed": []}
    assert terminator.calls == []


def test_owned_process_is_terminated_only_when_identity_still_matches(tmp_path):
    terminator = RecordingTerminator()
    supervisor = ProcessSupervisor.sqlite(
        tmp_path / "processes.sqlite3",
        inspector=FakeInspector({101: _identity()}),
        terminator=terminator,
    )
    supervisor.register(
        crawl_id="crawl-1",
        platform="wb",
        identity=_identity(),
        ownership="owned",
        process_role="crawler",
    )

    result = supervisor.cancel_crawl("crawl-1")

    assert result["terminated"] == [101]
    assert terminator.calls == [101]


def test_pid_reuse_or_command_mismatch_is_never_terminated(tmp_path):
    terminator = RecordingTerminator()
    supervisor = ProcessSupervisor.sqlite(
        tmp_path / "processes.sqlite3",
        inspector=FakeInspector({101: _identity(started_at="2026-08-12T11:00:00Z", fingerprint="other")}),
        terminator=terminator,
    )
    supervisor.register(
        crawl_id="crawl-1",
        platform="wb",
        identity=_identity(),
        ownership="owned",
        process_role="crawler",
    )

    result = supervisor.cancel_crawl("crawl-1")

    assert result["mismatched"] == [101]
    assert terminator.calls == []


def test_cancellation_is_idempotent_and_does_not_touch_other_crawls(tmp_path):
    terminator = RecordingTerminator()
    identities = {101: _identity(101), 202: _identity(202, fingerprint="def")}
    supervisor = ProcessSupervisor.sqlite(
        tmp_path / "processes.sqlite3",
        inspector=FakeInspector(identities),
        terminator=terminator,
    )
    supervisor.register("crawl-1", "wb", _identity(101), "owned", "crawler")
    supervisor.register("crawl-2", "bili", _identity(202, fingerprint="def"), "owned", "crawler")

    first = supervisor.cancel_crawl("crawl-1")
    second = supervisor.cancel_crawl("crawl-1")

    assert first["terminated"] == [101]
    assert second == {"terminated": [], "borrowed": [], "mismatched": [], "failed": []}
    assert terminator.calls == [101]
    assert supervisor.list_processes("crawl-2")[0]["cleanup_status"] == "registered"


def test_cleanup_failure_is_persisted_for_status_reporting(tmp_path):
    supervisor = ProcessSupervisor.sqlite(
        tmp_path / "processes.sqlite3",
        inspector=FakeInspector({101: _identity()}),
        terminator=RecordingTerminator({101}),
    )
    supervisor.register("crawl-1", "wb", _identity(), "owned", "crawler")

    result = supervisor.cancel_crawl("crawl-1")

    assert result["failed"] == [101]
    assert supervisor.list_processes("crawl-1")[0]["cleanup_status"] == "failed"


def test_process_ledger_has_unique_identity_per_crawl_platform_role(tmp_path):
    path = tmp_path / "processes.sqlite3"
    supervisor = ProcessSupervisor.sqlite(
        path,
        inspector=FakeInspector(),
        terminator=RecordingTerminator(),
    )
    supervisor.register("crawl-1", "wb", _identity(), "owned", "crawler")

    connection = sqlite3.connect(path)
    indexes = connection.execute("PRAGMA index_list(crawl_processes)").fetchall()
    connection.close()

    assert any(row[1] == "uq_crawl_process_identity" and row[2] == 1 for row in indexes)
    assert supervisor.list_processes("crawl-1")[0]["parent_pid"] == 55
