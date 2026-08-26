import hashlib
import inspect
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from ReportEngine.run_manifest import ReportRunCoordinator
import ReportEngine.agent as report_agent_module
from SingleEngineApp.run_state import RunManifestStore, RunStateError


RUN_ID = "20260825_171411_44d80f8f2f87"
QUERY = "分析瑞幸八月新品内容及大众反馈情况"
ENGINES = ("query", "media", "insight")


def _coordinator(tmp_path):
    return ReportRunCoordinator(project_root=tmp_path)


def _write_dependency(tmp_path, engine, *, query=QUERY, status="completed"):
    store = RunManifestStore(tmp_path)
    manifest = store.create_running(RUN_ID, engine, query)
    if status == "running":
        return manifest, None
    if status == "failed":
        return (
            store.mark_failed(
                RUN_ID,
                engine,
                query=query,
                error_code="ENGINE_FAILED",
                error_message="分析失败",
            ),
            None,
        )

    output = tmp_path / f"{engine}_engine_streamlit_reports"
    output.mkdir(parents=True, exist_ok=True)
    report = output / f"{engine}.md"
    state = output / f"{engine}.json"
    report.write_text(f"# {engine}\n\n{query}\n", encoding="utf-8")
    state.write_text("{}", encoding="utf-8")
    return (
        store.mark_completed(
            RUN_ID,
            engine,
            query=query,
            report_path=report,
            state_path=state,
            completed_paragraphs=1,
            total_paragraphs=1,
        ),
        report,
    )


def test_ready_run_loads_exact_manifest_reports_and_omits_global_forum(tmp_path):
    paths = {}
    for engine in ENGINES:
        _, paths[engine] = _write_dependency(tmp_path, engine)
    coordinator = _coordinator(tmp_path)

    inspection = coordinator.inspect_dependencies(RUN_ID, QUERY)
    bundle = coordinator.load_inputs(RUN_ID, QUERY)

    assert inspection.status == "ready"
    assert inspection.ready is True
    assert bundle.reports == [
        paths[engine].read_text(encoding="utf-8")
        for engine in ENGINES
    ]
    assert bundle.forum_logs == ""
    assert bundle.report_paths == tuple(str(paths[engine].resolve()) for engine in ENGINES)


@pytest.mark.parametrize("missing_engine", ENGINES)
def test_missing_or_running_dependency_is_waiting(tmp_path, missing_engine):
    for engine in ENGINES:
        if engine == missing_engine:
            continue
        _write_dependency(tmp_path, engine)

    inspection = _coordinator(tmp_path).inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "waiting"
    assert inspection.ready is False
    assert missing_engine in inspection.pending_engines


def test_running_dependency_is_waiting(tmp_path):
    for engine in ENGINES:
        _write_dependency(
            tmp_path,
            engine,
            status="running" if engine == "insight" else "completed",
        )

    inspection = _coordinator(tmp_path).inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "waiting"
    assert inspection.pending_engines == ("insight",)


def test_failed_dependency_is_terminal_and_partial_report_is_disabled(tmp_path):
    for engine in ENGINES:
        _write_dependency(
            tmp_path,
            engine,
            status="failed" if engine == "media" else "completed",
        )

    inspection = _coordinator(tmp_path).inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "dependency_failed"
    assert inspection.error_code == "REPORT_DEPENDENCY_FAILED"
    assert inspection.failed_engines == ("media",)
    with pytest.raises(Exception):
        _coordinator(tmp_path).load_inputs(RUN_ID, QUERY)


def test_query_mismatch_fails_closed(tmp_path):
    for engine in ENGINES:
        _write_dependency(
            tmp_path,
            engine,
            query="其他任务" if engine == "query" else QUERY,
        )

    inspection = _coordinator(tmp_path).inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "dependency_failed"
    assert inspection.error_code == "REPORT_QUERY_MISMATCH"


def test_completed_dependency_path_must_stay_in_its_engine_output(tmp_path):
    for engine in ("media", "insight"):
        _write_dependency(tmp_path, engine)
    store = RunManifestStore(tmp_path)
    store.create_running(RUN_ID, "query", QUERY)
    outside = tmp_path / "outside"
    outside.mkdir()
    report = outside / "query.md"
    state = outside / "query.json"
    report.write_text("wrong location", encoding="utf-8")
    state.write_text("{}", encoding="utf-8")
    store.mark_completed(
        RUN_ID,
        "query",
        query=QUERY,
        report_path=report,
        state_path=state,
    )

    inspection = _coordinator(tmp_path).inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "dependency_failed"
    assert inspection.error_code == "RUN_MANIFEST_INVALID"


def test_completed_dependency_digest_is_verified_before_loading(tmp_path):
    reports = {}
    for engine in ENGINES:
        _, reports[engine] = _write_dependency(tmp_path, engine)
    reports["insight"].write_text("tampered", encoding="utf-8")

    inspection = _coordinator(tmp_path).inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "dependency_failed"
    assert inspection.error_code == "RUN_REPORT_DIGEST_MISMATCH"


def test_stale_running_dependencies_become_explicit_timeout(tmp_path):
    for engine in ENGINES:
        _write_dependency(tmp_path, engine, status="running")
    store = RunManifestStore(tmp_path)
    created_at = datetime.fromisoformat(store.load(RUN_ID, "query").created_at)
    coordinator = ReportRunCoordinator(
        project_root=tmp_path,
        readiness_timeout_seconds=60,
        now_provider=lambda: created_at + timedelta(seconds=61),
    )

    inspection = coordinator.inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "dependency_timeout"
    assert inspection.ready is False
    assert inspection.error_code == "REPORT_DEPENDENCY_TIMEOUT"
    assert set(inspection.pending_engines) == set(ENGINES)


def test_legacy_file_count_and_latest_file_readiness_are_removed():
    source = inspect.getsource(report_agent_module)

    assert "class FileCountBaseline" not in source
    assert "get_latest_files" not in source
    assert "check_input_files" not in source
    assert "report_baseline.json" not in source


def test_old_flat_directory_reports_cannot_unlock_a_new_run(tmp_path):
    for engine in ENGINES:
        output = tmp_path / f"{engine}_engine_streamlit_reports"
        output.mkdir()
        for index in range(3):
            (output / f"old-{index}.md").write_text(
                f"old {engine} report {index}",
                encoding="utf-8",
            )
    coordinator = _coordinator(tmp_path)

    inspection = coordinator.inspect_dependencies(RUN_ID, QUERY)

    assert inspection.status == "waiting"
    assert inspection.ready is False
    assert set(inspection.pending_engines) == set(ENGINES)
    with pytest.raises(Exception):
        coordinator.load_inputs(RUN_ID, QUERY)


def test_report_engine_manifest_can_be_created_and_loaded(tmp_path):
    store = RunManifestStore(tmp_path)

    created = store.create_running(RUN_ID, "report", QUERY)
    loaded = store.load(RUN_ID, "report")

    assert created.engine == "report"
    assert loaded == created


def test_concurrent_create_running_allows_exactly_one_creator(tmp_path):
    barrier = threading.Barrier(2)

    def create():
        store = RunManifestStore(tmp_path)
        barrier.wait()
        try:
            return store.create_running(RUN_ID, "report", QUERY).status
        except RunStateError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _index: create(), range(2)))

    assert outcomes.count("running") == 1
    assert outcomes.count("RUN_MANIFEST_INVALID") == 1
    assert RunManifestStore(tmp_path).load(RUN_ID, "report").status == "running"
    assert list((tmp_path / ".bettafish" / "runs" / RUN_ID).glob("*.lock")) == []


def test_late_failure_cannot_downgrade_completed_manifest(tmp_path):
    store = RunManifestStore(tmp_path)
    report = tmp_path / "final_reports" / "report.html"
    state = tmp_path / "final_reports" / "report.json"
    report.parent.mkdir()
    report.write_text("complete", encoding="utf-8")
    state.write_text("{}", encoding="utf-8")
    store.create_running(RUN_ID, "report", QUERY)
    store.mark_completed(
        RUN_ID,
        "report",
        query=QUERY,
        report_path=report,
        state_path=state,
    )

    with pytest.raises(RunStateError) as captured:
        store.mark_failed(
            RUN_ID,
            "report",
            query=QUERY,
            error_code="LATE_FAILURE",
            error_message="late",
        )

    assert captured.value.code == "RUN_MANIFEST_INVALID"
    assert store.load(RUN_ID, "report").status == "completed"


def test_concurrent_terminal_updates_choose_one_monotonic_terminal(tmp_path):
    store = RunManifestStore(tmp_path)
    report = tmp_path / "final_reports" / "report.html"
    state = tmp_path / "final_reports" / "report.json"
    report.parent.mkdir()
    report.write_text("complete", encoding="utf-8")
    state.write_text("{}", encoding="utf-8")
    store.create_running(RUN_ID, "report", QUERY)
    barrier = threading.Barrier(2)

    def complete():
        barrier.wait()
        try:
            return RunManifestStore(tmp_path).mark_completed(
                RUN_ID,
                "report",
                query=QUERY,
                report_path=report,
                state_path=state,
            ).status
        except RunStateError as exc:
            return exc.code

    def fail():
        barrier.wait()
        try:
            return RunManifestStore(tmp_path).mark_failed(
                RUN_ID,
                "report",
                query=QUERY,
                error_code="REPORT_FAILED",
                error_message="failed",
            ).status
        except RunStateError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(complete), pool.submit(fail)]
        outcomes = [future.result() for future in outcomes]

    assert len(set(outcomes) & {"completed", "failed"}) == 1
    assert outcomes.count("RUN_MANIFEST_INVALID") == 1
    assert store.load(RUN_ID, "report").status in {"completed", "failed"}
    assert list((tmp_path / ".bettafish" / "runs" / RUN_ID).glob("*.lock")) == []
