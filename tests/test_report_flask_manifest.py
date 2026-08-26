from pathlib import Path
import threading

import pytest
from flask import Flask

import ReportEngine.flask_interface as report_api
from ReportEngine.run_manifest import ReportInputBundle, ReportRunCoordinator
from ReportEngine.state import ReportState, SectionRunState
from SingleEngineApp.run_state import RunManifestStore


RUN_ID = "20260825_171411_44d80f8f2f87"
QUERY = "分析瑞幸八月新品内容及大众反馈情况"
REAL_THREAD = threading.Thread


def _write_dependencies(tmp_path):
    store = RunManifestStore(tmp_path)
    for engine in ("query", "media", "insight"):
        output = tmp_path / f"{engine}_engine_streamlit_reports"
        output.mkdir(parents=True)
        report = output / f"{engine}.md"
        state = output / f"{engine}.json"
        report.write_text(f"# {engine}\n\n{QUERY}\n", encoding="utf-8")
        state.write_text("{}", encoding="utf-8")
        store.create_running(RUN_ID, engine, QUERY)
        store.mark_completed(
            RUN_ID,
            engine,
            query=QUERY,
            report_path=report,
            state_path=state,
            completed_paragraphs=1,
            total_paragraphs=1,
        )


class FakeReportAgent:
    def __init__(self, root, *, fail=False):
        self.root = Path(root)
        self.fail = fail
        self.calls = 0
        self.state = None

    def generate_report(
        self,
        *,
        query,
        reports,
        forum_logs,
        custom_template,
        save_report,
        task_id,
    ):
        self.calls += 1
        assert len(reports) == 3
        assert forum_logs == ""
        if self.fail:
            raise RuntimeError("model unavailable")
        output = self.root / "final_reports"
        output.mkdir(exist_ok=True)
        report = output / f"{task_id}.html"
        state = output / f"{task_id}.json"
        html = f"<html><body>{query}</body></html>"
        report.write_text(html, encoding="utf-8")
        report_state = ReportState(task_id=task_id, query=query)
        report_state.mark_processing()
        report_state.section_states["1.0"] = SectionRunState(
            "1.0", required=True, status="validated"
        )
        report_state.mark_rendering()
        report_state.mark_render_validated()
        report_state.mark_completed(report)
        report_state.save_to_file(state)
        self.state = report_state
        return {
            "html_content": html,
            "report_filename": report.name,
            "report_filepath": str(report),
            "report_relative_path": report.relative_to(self.root).as_posix(),
            "state_filepath": str(state),
            "state_relative_path": state.relative_to(self.root).as_posix(),
        }


class BarrierFakeReportAgent(FakeReportAgent):
    def __init__(self, root, published, release):
        super().__init__(root)
        self.published = published
        self.release = release

    def generate_report(self, **kwargs):
        kwargs.pop("progress_callback", None)
        result = super().generate_report(**kwargs)
        self.published.set()
        assert self.release.wait(5), "test did not release generated artifacts"
        return result


class ImmediateThread:
    def __init__(self, *, target, args, daemon):
        self.target = target
        self.args = args

    def start(self):
        self.target(*self.args)


@pytest.fixture
def api(tmp_path, monkeypatch):
    store = RunManifestStore(tmp_path)
    coordinator = ReportRunCoordinator(tmp_path, store=store)
    agent = FakeReportAgent(tmp_path)
    monkeypatch.setattr(report_api, "manifest_store", store, raising=False)
    monkeypatch.setattr(report_api, "report_coordinator", coordinator, raising=False)
    monkeypatch.setattr(report_api, "report_agent", agent)
    monkeypatch.setattr(report_api, "current_task", None)
    monkeypatch.setattr(report_api.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(report_api, "clear_report_log", lambda: None)
    app = Flask(__name__)
    app.register_blueprint(report_api.report_bp, url_prefix="/api/report")
    app.testing = True
    return app.test_client(), store, agent, tmp_path


def test_status_without_run_id_is_legacy_disabled(api):
    client, _, _, _ = api

    response = client.get("/api/report/status")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["engines_ready"] is False
    assert payload["run_status"] == "run_id_required"


def test_generate_requires_run_id(api):
    client, _, agent, _ = api

    response = client.post("/api/report/generate", json={"query": QUERY})

    assert response.status_code == 400
    assert response.get_json()["error_code"] == "RUN_ID_REQUIRED"
    assert agent.calls == 0


def test_ready_run_generates_once_and_persists_completed_report_manifest(api):
    client, store, agent, tmp_path = api
    _write_dependencies(tmp_path)

    first = client.post(
        "/api/report/generate",
        json={"run_id": RUN_ID, "query": QUERY},
    )
    second = client.post(
        "/api/report/generate",
        json={"run_id": RUN_ID, "query": QUERY},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert agent.calls == 1
    manifest = store.load(RUN_ID, "report")
    assert manifest.status == "completed"
    assert manifest.query == QUERY
    assert manifest.report_path.startswith("final_reports/")
    assert first.get_json()["task_id"] == RUN_ID
    assert second.get_json()["task"]["status"] == "completed"


def test_failed_generation_persists_failed_report_manifest(api, monkeypatch):
    client, store, _, tmp_path = api
    _write_dependencies(tmp_path)
    failing = FakeReportAgent(tmp_path, fail=True)
    monkeypatch.setattr(report_api, "report_agent", failing)

    response = client.post(
        "/api/report/generate",
        json={"run_id": RUN_ID, "query": QUERY},
    )

    assert response.status_code == 200
    assert store.load(RUN_ID, "report").status == "failed"
    progress = client.get(f"/api/report/progress/{RUN_ID}")
    assert progress.get_json()["task"]["status"] == "error"


def test_unknown_progress_is_not_synthetic_completion(api):
    client, _, _, _ = api

    response = client.get("/api/report/progress/20260825_unknown")

    assert response.status_code == 404
    assert response.get_json()["success"] is False


def test_completed_result_recovers_from_manifest_after_memory_is_cleared(api, monkeypatch):
    client, _, _, tmp_path = api
    _write_dependencies(tmp_path)
    client.post(
        "/api/report/generate",
        json={"run_id": RUN_ID, "query": QUERY},
    )
    monkeypatch.setattr(report_api, "current_task", None)

    status = client.get(
        "/api/report/status",
        query_string={"run_id": RUN_ID, "query": QUERY},
    )
    result = client.get(f"/api/report/result/{RUN_ID}")

    assert status.get_json()["current_task"]["status"] == "completed"
    assert result.status_code == 200
    assert QUERY in result.get_data(as_text=True)


def test_cancelled_publication_never_becomes_completed_manifest(api, monkeypatch):
    client, store, _, tmp_path = api
    store.create_running(RUN_ID, "report", QUERY, total_paragraphs=1)
    task = report_api.ReportTask(QUERY, RUN_ID)
    monkeypatch.setattr(report_api, "current_task", task)
    published = threading.Event()
    release = threading.Event()
    agent = BarrierFakeReportAgent(tmp_path, published, release)
    monkeypatch.setattr(report_api, "report_agent", agent)
    input_bundle = ReportInputBundle(
        reports=["Q", "M", "I"],
        report_paths=("q", "m", "i"),
        forum_logs="",
    )
    worker = REAL_THREAD(
        target=report_api.run_report_generation,
        args=(task, QUERY, input_bundle),
    )
    worker.start()
    assert published.wait(5), "agent did not publish test artifacts"

    response = client.post(f"/api/report/cancel/{RUN_ID}")
    release.set()
    worker.join(5)

    assert not worker.is_alive()
    assert response.status_code == 200
    manifest = store.load(RUN_ID, "report")
    assert manifest.status == "failed"
    assert manifest.error_code == "REPORT_CANCELLED"
    assert not (tmp_path / "final_reports" / f"{RUN_ID}.html").exists()
    assert not (tmp_path / "final_reports" / f"{RUN_ID}.json").exists()
