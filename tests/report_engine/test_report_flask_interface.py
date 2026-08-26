from pathlib import Path
from types import SimpleNamespace
import threading

import pytest
from flask import Flask

from ReportEngine.errors import ReportEngineError
from ReportEngine import flask_interface
from ReportEngine.run_manifest import ReportInputBundle, ReportRunCoordinator
from ReportEngine.state import ReportState, SectionRunState
from SingleEngineApp.run_state import RunManifestStore


RUN_ID = "20260826_report_api_test"
QUERY = "test query"


class SuccessfulAgent:
    def __init__(self, root, *, completed=True):
        self.root = Path(root)
        self.completed = completed
        self.state = None

    def generate_report(self, **kwargs):
        kwargs["progress_callback"](
            {
                "section_id": "1.0",
                "status": "validated",
                "applicable_section_count": 2,
                "validated_section_count": 1,
                "omitted_section_count": 1,
            }
        )
        return self._publish(kwargs)

    def _publish(self, kwargs):
        output = self.root / "final_reports"
        output.mkdir(exist_ok=True)
        report = output / f"{kwargs['task_id']}.html"
        state = output / f"{kwargs['task_id']}.json"
        report.write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
        report_state = ReportState(task_id=kwargs["task_id"], query=kwargs["query"])
        report_state.mark_processing()
        report_state.section_states["1.0"] = SectionRunState(
            "1.0", required=True, status="validated"
        )
        report_state.mark_rendering()
        report_state.mark_render_validated()
        if self.completed:
            report_state.mark_completed(report)
        else:
            report_state.status = "validated"
        report_state.save_to_file(state)
        self.state = report_state
        return {
            "html_content": report.read_text(encoding="utf-8"),
            "report_filename": report.name,
            "report_filepath": str(report),
            "report_relative_path": f"final_reports/{report.name}",
            "state_filepath": str(state),
            "state_relative_path": f"final_reports/{state.name}",
        }


class BarrierAgent(SuccessfulAgent):
    def __init__(self, root, published, release):
        super().__init__(root)
        self.published = published
        self.release = release

    def generate_report(self, **kwargs):
        kwargs["progress_callback"](
            {
                "section_id": "1.0",
                "status": "validated",
                "applicable_section_count": 1,
                "validated_section_count": 1,
                "omitted_section_count": 0,
            }
        )
        result = self._publish(kwargs)
        self.published.set()
        assert self.release.wait(5), "test did not release generated artifacts"
        return result


class BoundaryPathAgent(SuccessfulAgent):
    def __init__(self, root, path_kind):
        super().__init__(root)
        self.path_kind = path_kind

    def generate_report(self, **kwargs):
        output = self.root / "final_reports"
        output.mkdir(exist_ok=True)
        token = kwargs["task_id"][:64]
        report = output / f"final_report_{token}_new.html"
        state_path = output / f"report_state_{token}_new.json"
        if self.path_kind == "outside_report":
            report = self.root / f"outside_{token}.html"
        elif self.path_kind == "outside_state":
            state_path = self.root / f"outside_{token}.json"
        elif self.path_kind == "temp_report":
            report = output / f"final_report_{token}_new.tmp.html"
        elif self.path_kind == "temp_state":
            state_path = output / f"report_state_{token}_new.tmp.json"
        report.write_text("report", encoding="utf-8")
        state = ReportState(task_id=kwargs["task_id"], query=kwargs["query"])
        state.mark_processing()
        state.section_states["1.0"] = SectionRunState(
            "1.0", required=True, status="validated"
        )
        state.mark_rendering()
        state.mark_render_validated()
        state.mark_completed(report)
        state.save_to_file(state_path)
        self.state = state
        return {
            "html_content": "report",
            "report_filename": report.name,
            "report_filepath": str(report),
            "report_relative_path": report.name,
            "state_filepath": str(state_path),
            "state_relative_path": state_path.name,
        }


class FailingAgent:
    state = SimpleNamespace(
        status="failed", render_status="failed", integrity_validated=False
    )

    def generate_report(self, **_kwargs):
        raise ReportEngineError(
            "REQUIRED_SECTION_FAILED", "required section 1.0 failed"
        )


class UnexpectedFailingAgent:
    state = SimpleNamespace(
        status="failed", render_status="failed", integrity_validated=False
    )

    def generate_report(self, **_kwargs):
        raise RuntimeError("raw source secret should not escape")


@pytest.fixture
def report_api(tmp_path, monkeypatch):
    store = RunManifestStore(tmp_path)
    coordinator = ReportRunCoordinator(tmp_path, store=store)
    monkeypatch.setattr(flask_interface, "manifest_store", store)
    monkeypatch.setattr(flask_interface, "report_coordinator", coordinator)
    monkeypatch.setattr(flask_interface, "current_task", None)
    monkeypatch.setattr(flask_interface, "report_agent", SuccessfulAgent(tmp_path))
    app = Flask(__name__)
    app.register_blueprint(flask_interface.report_bp, url_prefix="/api/report")
    app.config["TESTING"] = True
    return app.test_client(), store, tmp_path


def bundle():
    return ReportInputBundle(
        reports=["Q", "M", "I"], report_paths=("q", "m", "i"), forum_logs=""
    )


def running_task(store):
    store.create_running(RUN_ID, "report", QUERY, total_paragraphs=1)
    task = flask_interface.ReportTask(QUERY, RUN_ID)
    flask_interface.current_task = task
    return task


def test_progress_never_fakes_completed_for_unknown_task(report_api):
    client, _, _ = report_api

    response = client.get("/api/report/progress/missing-task")

    assert response.status_code == 404
    assert response.get_json()["error_code"] == "TASK_NOT_FOUND"


def test_report_task_serialization_contains_safe_section_and_run_fields(report_api):
    _, _, _ = report_api
    task = flask_interface.ReportTask(QUERY, RUN_ID, custom_template="raw prompt")
    task.update_section_progress(
        {
            "section_id": "2.1",
            "applicable_section_count": 3,
            "validated_section_count": 2,
            "omitted_section_count": 1,
        }
    )

    payload = task.to_dict()

    assert payload["run_id"] == RUN_ID
    assert payload["current_section_id"] == "2.1"
    assert payload["validated_section_count"] == 2
    assert "custom_template" not in payload
    assert "raw prompt" not in repr(payload)


def test_success_assigns_result_only_after_agent_completed_publication(report_api):
    _, store, _ = report_api
    task = running_task(store)

    flask_interface.run_report_generation(task, QUERY, bundle())

    assert task.status == "completed"
    assert task.report_validated is True
    assert task.report_file_ready is True
    assert task.current_section_id == "1.0"
    assert store.load(RUN_ID, "report").status == "completed"


def test_uncompleted_agent_state_cannot_claim_returned_files(report_api, monkeypatch):
    _, store, root = report_api
    task = running_task(store)
    monkeypatch.setattr(
        flask_interface, "report_agent", SuccessfulAgent(root, completed=False)
    )

    flask_interface.run_report_generation(task, QUERY, bundle())

    assert task.status == "error"
    assert task.error_code == "REPORT_NOT_READY"
    assert task.html_content == ""
    assert task.report_file_path == ""
    assert store.load(RUN_ID, "report").status == "failed"
    assert list((root / "final_reports").glob(f"{RUN_ID}.*")) == []


def test_required_section_error_is_exposed_without_html(report_api, monkeypatch):
    client, store, _ = report_api
    task = running_task(store)
    monkeypatch.setattr(flask_interface, "report_agent", FailingAgent())

    flask_interface.run_report_generation(task, QUERY, bundle())
    payload = client.get(f"/api/report/progress/{RUN_ID}").get_json()["task"]

    assert payload["status"] == "error"
    assert payload["error_code"] == "REQUIRED_SECTION_FAILED"
    assert payload["has_result"] is False
    assert payload["report_file_ready"] is False
    assert flask_interface.current_task is task


def test_unexpected_error_is_stable_and_does_not_expose_source(report_api, monkeypatch):
    client, store, _ = report_api
    task = running_task(store)
    monkeypatch.setattr(flask_interface, "report_agent", UnexpectedFailingAgent())

    flask_interface.run_report_generation(task, QUERY, bundle())
    payload = client.get(f"/api/report/progress/{RUN_ID}").get_json()["task"]

    assert payload["error_code"] == "RUNTIME_FAILURE"
    assert "raw source secret" not in repr(payload)


def test_download_rejects_temporary_or_unvalidated_path(report_api):
    client, _, root = report_api
    task = flask_interface.ReportTask(QUERY, RUN_ID)
    task.status = "running"
    task.report_file_path = str(root / "final_reports" / ".report.tmp")
    flask_interface.current_task = task

    response = client.get(f"/api/report/download/{RUN_ID}")

    assert response.status_code == 400
    assert response.get_json()["error_code"] == "REPORT_NOT_READY"


def test_cancelled_task_remains_queryable(report_api):
    client, store, _ = report_api
    task = running_task(store)
    task.update_status("running", 20)

    cancelled = client.post(f"/api/report/cancel/{RUN_ID}")
    progress = client.get(f"/api/report/progress/{RUN_ID}")

    assert cancelled.status_code == 200
    assert progress.status_code == 200
    assert progress.get_json()["task"]["status"] == "cancelled"


def test_generate_unexpected_boundary_error_is_sanitized(report_api, monkeypatch):
    client, _, _ = report_api

    def fail_inspection(_run_id, _query):
        raise RuntimeError("raw source secret should not escape")

    monkeypatch.setattr(
        flask_interface.report_coordinator,
        "inspect_dependencies",
        fail_inspection,
    )

    response = client.post(
        "/api/report/generate", json={"run_id": RUN_ID, "query": QUERY}
    )
    payload = response.get_json()

    assert response.status_code == 500
    assert payload["error_code"] == "RUNTIME_FAILURE"
    assert "raw source secret" not in repr(payload)


def test_worker_start_failure_persists_queryable_runtime_failure(
    report_api, monkeypatch
):
    client, store, _ = report_api
    monkeypatch.setattr(flask_interface, "generation_in_progress", False)
    monkeypatch.setattr(
        flask_interface.report_coordinator,
        "inspect_dependencies",
        lambda _run_id, _query: SimpleNamespace(
            ready=True, error_code=None, error_message="", pending_engines=()
        ),
    )
    monkeypatch.setattr(
        flask_interface.report_coordinator,
        "load_inputs",
        lambda _run_id, _query: bundle(),
    )

    def fail_start(_thread):
        raise RuntimeError("raw worker launch secret should not escape")

    monkeypatch.setattr(flask_interface.threading.Thread, "start", fail_start)

    response = client.post(
        "/api/report/generate", json={"run_id": RUN_ID, "query": QUERY}
    )
    payload = response.get_json()
    progress = client.get(f"/api/report/progress/{RUN_ID}")
    retry = client.post(
        "/api/report/generate", json={"run_id": RUN_ID, "query": QUERY}
    )

    assert response.status_code == 500
    assert payload["error_code"] == "RUNTIME_FAILURE"
    assert "raw worker launch secret" not in repr(payload)
    assert progress.status_code == 200
    assert progress.get_json()["task"]["status"] == "error"
    assert progress.get_json()["task"]["error_code"] == "RUNTIME_FAILURE"
    assert flask_interface.current_task.status == "error"
    assert flask_interface.current_task.error_code == "RUNTIME_FAILURE"
    manifest = store.load(RUN_ID, "report")
    assert manifest.status == "failed"
    assert manifest.error_code == "RUNTIME_FAILURE"
    assert flask_interface.generation_in_progress is False
    assert retry.status_code == 409
    assert retry.get_json()["error_code"] == "RUNTIME_FAILURE"
    assert retry.get_json()["task"]["status"] == "error"


def test_report_log_is_strict_allowlist_and_cursor_tracks_capped_window(
    report_api, monkeypatch
):
    client, _, root = report_api
    log_path = root / "report.log"
    monkeypatch.setattr(flask_interface.settings, "LOG_FILE", str(log_path))
    model_secret = "RAW_MODEL_PAYLOAD_56c9"
    http_secret = "HTTP_BODY_PRIVATE_92ad"
    lines = [
        f"2026-08-26 12:00:{index % 60:02d}.000 | INFO | report - event {index}"
        for index in range(1, 204)
    ]
    lines.extend(
        (
            f"2026-08-26 12:04:00.000 | INFO | report - {model_secret}",
            "2026-08-26 12:04:01.000 | ERROR | report - "
            f"code=RUNTIME_FAILURE response={http_secret}",
        )
    )
    log_path.write_text("\n".join(lines), encoding="utf-8")

    first = client.get("/api/report/log").get_json()

    assert first["success"] is True
    assert len(first["log_lines"]) == 200
    assert len(first["log_cursor"]) == 64
    assert first["log_lines"][0]["sequence"] == 6
    assert first["log_lines"][-1]["sequence"] == 205
    assert set(first["log_lines"][-1]) == {
        "sequence",
        "timestamp",
        "level",
        "event_code",
        "message",
    }
    assert first["log_lines"][-1]["event_code"] == "RUNTIME_FAILURE"
    assert {entry["message"] for entry in first["log_lines"]} <= {
        "报告日志事件",
        "报告处理发生错误",
        "报告服务运行失败",
    }
    assert model_secret not in repr(first)
    assert http_secret not in repr(first)

    with log_path.open("a", encoding="utf-8") as stream:
        stream.write("\n2026-08-26 12:04:02.000 | INFO | report - later event")
    second = client.get("/api/report/log").get_json()

    assert len(second["log_lines"]) == 200
    assert second["log_cursor"] != first["log_cursor"]
    assert second["log_lines"][0]["sequence"] == 7
    assert second["log_lines"][-1]["sequence"] == 206


def test_report_log_reads_only_bounded_tail_and_discards_partial_hostile_line(
    report_api, monkeypatch
):
    client, _, root = report_api
    log_path = root / "report.log"
    monkeypatch.setattr(flask_interface.settings, "LOG_FILE", str(log_path))
    secret = "PRIVATE_MULTIMEGABYTE_SECRET"
    log_path.write_bytes(
        (secret.encode("ascii") + b"x" * (3 * 1024 * 1024))
        + b"\n2026-08-26 12:00:00.000 | INFO | report - safe event\n"
    )
    original_open = Path.open
    read_sizes = []

    class ReadSpy:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def __getattr__(self, name):
            return getattr(self.handle, name)

        def read(self, size=-1):
            read_sizes.append(size)
            return self.handle.read(size)

    def spy_open(path, *args, **kwargs):
        return ReadSpy(original_open(path, *args, **kwargs))

    monkeypatch.setattr(Path, "open", spy_open)

    first = client.get("/api/report/log").get_json()
    first_cursor = first["log_cursor"]
    log_path.write_bytes(
        b"2026-08-26 12:00:01.000 | ERROR | report - code=RUNTIME_FAILURE\n"
    )
    second = client.get("/api/report/log").get_json()

    assert first["success"] is True
    assert len(first["log_lines"]) <= 200
    assert secret not in repr(first)
    assert read_sizes
    assert all(0 <= size <= flask_interface._MAX_LOG_BYTES for size in read_sizes)
    assert second["log_cursor"] != first_cursor
    assert second["log_lines"][-1]["event_code"] == "RUNTIME_FAILURE"


def test_download_requires_manifest_bound_state_file(report_api):
    client, store, _ = report_api
    task = running_task(store)
    flask_interface.run_report_generation(task, QUERY, bundle())
    Path(task.state_file_path).unlink()

    response = client.get(f"/api/report/download/{RUN_ID}")

    assert response.status_code == 400
    assert response.get_json()["error_code"] == "REPORT_NOT_READY"


@pytest.mark.parametrize("tamper", ("arbitrary", "task_id", "query", "path"))
def test_completed_recovery_rejects_unbound_or_tampered_state(
    report_api, tamper, monkeypatch
):
    client, store, root = report_api
    task = running_task(store)
    flask_interface.run_report_generation(task, QUERY, bundle())
    report_path = Path(task.report_file_path)
    state_path = Path(task.state_file_path)
    if tamper == "arbitrary":
        state_path.write_text("{}", encoding="utf-8")
    else:
        replacement_report = report_path
        replacement_task_id = RUN_ID
        replacement_query = QUERY
        if tamper == "task_id":
            replacement_task_id = "20260826_other_report"
        elif tamper == "query":
            replacement_query = "other query"
        else:
            replacement_report = root / "final_reports" / "other-report.html"
            replacement_report.write_text("other", encoding="utf-8")
        replacement = ReportState(
            task_id=replacement_task_id, query=replacement_query
        )
        replacement.mark_processing()
        replacement.section_states["1.0"] = SectionRunState(
            "1.0", required=True, status="validated"
        )
        replacement.mark_rendering()
        replacement.mark_render_validated()
        replacement.mark_completed(replacement_report)
        replacement.save_to_file(state_path)
    monkeypatch.setattr(flask_interface, "current_task", None)

    response = client.get(f"/api/report/result/{RUN_ID}")
    progress = client.get(f"/api/report/progress/{RUN_ID}").get_json()["task"]

    assert response.status_code == 400
    assert response.get_json()["error_code"] == "REPORT_NOT_READY"
    assert progress["status"] != "completed"
    assert progress["error_code"] == "REPORT_NOT_READY"


def test_cancellation_after_agent_publication_cleans_only_owned_artifacts(
    report_api, monkeypatch
):
    client, store, root = report_api
    task = running_task(store)
    published = threading.Event()
    release = threading.Event()
    agent = BarrierAgent(root, published, release)
    monkeypatch.setattr(flask_interface, "report_agent", agent)
    output = root / "final_reports"
    output.mkdir(exist_ok=True)
    prior_report = output / "prior-report.html"
    prior_state = output / "prior-report.json"
    prior_report.write_text("prior", encoding="utf-8")
    prior_state.write_text("prior", encoding="utf-8")
    worker = threading.Thread(
        target=flask_interface.run_report_generation,
        args=(task, QUERY, bundle()),
    )
    worker.start()
    assert published.wait(5), "agent did not publish test artifacts"

    cancelled = client.post(f"/api/report/cancel/{RUN_ID}")
    release.set()
    worker.join(5)

    assert not worker.is_alive()
    assert cancelled.status_code == 200
    assert task.status == "cancelled"
    manifest = store.load(RUN_ID, "report")
    assert manifest.status == "failed"
    assert manifest.error_code == "REPORT_CANCELLED"
    assert prior_report.read_text(encoding="utf-8") == "prior"
    assert prior_state.read_text(encoding="utf-8") == "prior"
    assert not (output / f"{RUN_ID}.html").exists()
    assert not (output / f"{RUN_ID}.json").exists()


def test_generate_rejects_while_cancelled_worker_is_still_alive(report_api, monkeypatch):
    client, store, root = report_api
    task = running_task(store)
    published = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(flask_interface, "report_agent", BarrierAgent(root, published, release))
    monkeypatch.setattr(
        flask_interface.report_coordinator,
        "inspect_dependencies",
        lambda _run_id, _query: SimpleNamespace(
            ready=True, error_code=None, error_message="", pending_engines=()
        ),
    )
    monkeypatch.setattr(flask_interface.report_coordinator, "load_inputs", lambda _run_id, _query: bundle())

    worker = threading.Thread(
        target=flask_interface.run_report_generation,
        args=(task, QUERY, bundle()),
    )
    worker.start()
    assert published.wait(5), "agent did not publish test artifacts"

    cancelled = client.post(f"/api/report/cancel/{RUN_ID}")
    assert cancelled.status_code == 200

    overlap = client.post(
        "/api/report/generate", json={"run_id": "overlap-run", "query": QUERY}
    )
    assert overlap.status_code == 409
    assert overlap.get_json()["error_code"] == "REPORT_ENGINE_BUSY"
    assert flask_interface.current_task is task

    release.set()
    worker.join(5)
    assert not worker.is_alive()


def test_cancellation_cannot_reverse_completed_manifest(report_api):
    client, store, _ = report_api
    task = running_task(store)
    flask_interface.run_report_generation(task, QUERY, bundle())
    report_path = Path(task.report_file_path)
    state_path = Path(task.state_file_path)

    response = client.post(f"/api/report/cancel/{RUN_ID}")

    assert response.status_code == 409
    assert response.get_json()["error_code"] == "REPORT_NOT_CANCELLABLE"
    assert task.status == "completed"
    assert store.load(RUN_ID, "report").status == "completed"
    assert report_path.is_file()
    assert state_path.is_file()


def test_failed_run_never_deletes_preexisting_same_run_artifacts(
    report_api, monkeypatch
):
    _, store, root = report_api
    output = root / "final_reports"
    output.mkdir(exist_ok=True)
    prior_report = output / f"{RUN_ID}.html"
    prior_state_path = output / f"{RUN_ID}.json"
    prior_report.write_text("prior report", encoding="utf-8")
    prior_state = ReportState(task_id=RUN_ID, query=QUERY)
    prior_state.mark_processing()
    prior_state.section_states["1.0"] = SectionRunState(
        "1.0", required=True, status="validated"
    )
    prior_state.mark_rendering()
    prior_state.mark_render_validated()
    prior_state.mark_completed(prior_report)
    prior_state.save_to_file(prior_state_path)

    class ReusedArtifactAgent:
        state = prior_state

        def generate_report(self, **_kwargs):
            self.state.status = "validated"
            return {
                "html_content": "prior report",
                "report_filename": prior_report.name,
                "report_filepath": str(prior_report),
                "report_relative_path": f"final_reports/{prior_report.name}",
                "state_filepath": str(prior_state_path),
                "state_relative_path": f"final_reports/{prior_state_path.name}",
            }

    task = running_task(store)
    monkeypatch.setattr(flask_interface, "report_agent", ReusedArtifactAgent())

    flask_interface.run_report_generation(task, QUERY, bundle())

    assert task.status == "error"
    assert prior_report.read_text(encoding="utf-8") == "prior report"
    assert prior_state_path.is_file()


@pytest.mark.parametrize(
    "path_kind", ("outside_report", "outside_state", "temp_report", "temp_state")
)
def test_publication_rejects_outside_or_temporary_report_artifacts(
    report_api, monkeypatch, path_kind
):
    _, store, root = report_api
    task = running_task(store)
    monkeypatch.setattr(
        flask_interface, "report_agent", BoundaryPathAgent(root, path_kind)
    )

    flask_interface.run_report_generation(task, QUERY, bundle())

    assert task.status == "error"
    assert task.error_code == "REPORT_NOT_READY"
    assert store.load(RUN_ID, "report").status == "failed"


def test_snapshot_permission_failure_becomes_queryable_runtime_failure(
    report_api, monkeypatch
):
    _, store, _ = report_api
    task = running_task(store)

    def fail_snapshot():
        raise PermissionError("source secret in denied directory")

    monkeypatch.setattr(flask_interface, "_output_artifact_snapshot", fail_snapshot)

    flask_interface.run_report_generation(task, QUERY, bundle())

    assert task.status == "error"
    assert task.error_code == "RUNTIME_FAILURE"
    assert "source secret" not in repr(task.to_dict())
    assert store.load(RUN_ID, "report").status == "failed"


@pytest.mark.parametrize("sibling_kind", ("outside", "temp"))
def test_long_run_id_cleans_valid_owned_artifact_with_malformed_sibling(
    report_api, monkeypatch, sibling_kind
):
    _, store, root = report_api
    run_id = "r" * 80
    token = run_id[:64]
    store.create_running(run_id, "report", QUERY, total_paragraphs=1)
    task = flask_interface.ReportTask(QUERY, run_id)
    flask_interface.current_task = task
    output = root / "final_reports"
    output.mkdir(exist_ok=True)
    report = output / f"final_report_query_{token}_new.html"
    sibling = (
        root / f"outside_{token}.json"
        if sibling_kind == "outside"
        else output / f"report_state_{token}_new.tmp.json"
    )

    class CorruptSiblingAgent:
        state = SimpleNamespace(
            task_id=run_id,
            query=QUERY,
            status="validated",
            render_status="validated",
            integrity_validated=True,
        )

        def generate_report(self, **_kwargs):
            report.write_text("new report", encoding="utf-8")
            sibling.write_text("{}", encoding="utf-8")
            return {
                "html_content": "new report",
                "report_filename": report.name,
                "report_filepath": str(report),
                "report_relative_path": report.name,
                "state_filepath": str(sibling),
                "state_relative_path": sibling.name,
            }

    monkeypatch.setattr(flask_interface, "report_agent", CorruptSiblingAgent())

    flask_interface.run_report_generation(task, QUERY, bundle())

    assert task.status == "error"
    assert not report.exists()
    assert sibling.is_file()
    assert store.load(run_id, "report").status == "failed"


@pytest.mark.parametrize(
    ("route_name", "method", "url"),
    (
        ("status", "get", f"/api/report/status?run_id={RUN_ID}&query={QUERY}"),
        ("progress", "get", f"/api/report/progress/{RUN_ID}"),
        ("result", "get", f"/api/report/result/{RUN_ID}"),
        ("result_json", "get", f"/api/report/result/{RUN_ID}/json"),
        ("download", "get", f"/api/report/download/{RUN_ID}"),
        ("cancel", "post", f"/api/report/cancel/{RUN_ID}"),
        ("templates", "get", "/api/report/templates"),
        ("templates_read", "get", "/api/report/templates"),
    ),
)
def test_generic_endpoint_failures_are_sanitized(
    report_api, monkeypatch, route_name, method, url
):
    client, _, _ = report_api

    def secret_failure(*_args, **_kwargs):
        raise RuntimeError("source prompt secret must not escape")

    if route_name == "status":
        monkeypatch.setattr(
            flask_interface.report_coordinator,
            "inspect_dependencies",
            secret_failure,
        )
    elif route_name == "progress":
        monkeypatch.setattr(flask_interface, "_task_for_run", secret_failure)
    elif route_name in {"result", "result_json", "download"}:
        monkeypatch.setattr(flask_interface, "current_task", None)
        monkeypatch.setattr(flask_interface, "_load_completed_report", secret_failure)
    elif route_name == "cancel":
        task = flask_interface.ReportTask(QUERY, RUN_ID)
        task.status = "running"
        monkeypatch.setattr(flask_interface, "current_task", task)
        monkeypatch.setattr(flask_interface.manifest_store, "load", secret_failure)
    elif route_name == "templates":
        monkeypatch.setattr(flask_interface.os.path, "exists", secret_failure)
    else:
        monkeypatch.setattr(flask_interface, "open", secret_failure, raising=False)

    response = getattr(client, method)(url)
    payload = response.get_json()

    assert response.status_code == 500
    assert payload["error_code"] == "RUNTIME_FAILURE"
    assert "source prompt secret" not in repr(payload)
