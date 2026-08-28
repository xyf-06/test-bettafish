import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from SingleEngineApp.run_state import (
    RunManifest,
    RunManifestStore,
    RunStateError,
    decide_run_action,
    execution_key,
    view_key,
)


QUERY = "分析麦当劳八月新品内容以及大众反馈情况"
RUN_ID = "20260825_101447_a83f2c"


def make_store(tmp_path):
    return RunManifestStore(project_root=tmp_path)


def write_completed_files(tmp_path, engine="query", query=QUERY):
    output_dir = tmp_path / f"{engine}_engine_streamlit_reports"
    output_dir.mkdir(parents=True)
    report = output_dir / "report.md"
    state = output_dir / "state.json"
    content = f"# {engine} report\n\n有依据的内容。\n"
    report.write_bytes(content.encode("utf-8"))
    state.write_text(
        json.dumps(
            {"query": query, "is_completed": True, "final_report": content},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return report, state, content


def load_state(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return SimpleNamespace(**data)


@pytest.mark.parametrize(
    "run_id",
    ["../escape", "x", "含中文", "space value", "a" * 81, "a/b/c"],
)
def test_invalid_run_ids_are_rejected(tmp_path, run_id):
    with pytest.raises(RunStateError) as exc_info:
        make_store(tmp_path).manifest_path(run_id, "query")
    assert exc_info.value.code == "RUN_MANIFEST_INVALID"


def test_each_engine_has_an_independent_manifest_path(tmp_path):
    store = make_store(tmp_path)
    paths = {
        store.manifest_path(RUN_ID, engine)
        for engine in ("query", "media", "insight", "report")
    }
    assert len(paths) == 4
    assert {path.name for path in paths} == {
        "query.json", "media.json", "insight.json", "report.json"
    }
    assert all(path.parent.name == RUN_ID for path in paths)


def test_manifest_store_rejects_unknown_engine_name(tmp_path):
    with pytest.raises(RunStateError) as captured:
        make_store(tmp_path).manifest_path(RUN_ID, "unknown")

    assert captured.value.code == "RUN_MANIFEST_INVALID"


def test_manifest_round_trip_is_strict_and_atomic(tmp_path):
    store = make_store(tmp_path)
    manifest = store.create_running(RUN_ID, "query", QUERY, total_paragraphs=5)

    loaded = store.load(RUN_ID, "query")

    assert loaded == manifest
    assert loaded.status == "running"
    assert list(store.manifest_path(RUN_ID, "query").parent.glob("*.tmp")) == []
    payload = json.loads(store.manifest_path(RUN_ID, "query").read_text(encoding="utf-8"))
    payload["unexpected"] = True
    store.manifest_path(RUN_ID, "query").write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(RunStateError) as exc_info:
        store.load(RUN_ID, "query")
    assert exc_info.value.code == "RUN_MANIFEST_INVALID"


def test_completed_manifest_restores_exact_bound_files(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    report, state, content = write_completed_files(tmp_path)
    store.create_running(RUN_ID, "query", QUERY, total_paragraphs=1)
    manifest = store.mark_completed(
        RUN_ID,
        "query",
        query=QUERY,
        report_path=report,
        state_path=state,
        completed_paragraphs=1,
        total_paragraphs=1,
    )
    monkeypatch.setattr(Path, "glob", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("glob forbidden")))

    restored = store.restore_completed(
        RUN_ID,
        "query",
        query=QUERY,
        output_dir=tmp_path / "query_engine_streamlit_reports",
        state_loader=load_state,
    )

    assert restored.manifest == manifest
    assert restored.report_content == content
    assert restored.state.final_report == content
    assert manifest.content_digest == hashlib.sha256(report.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("mutation", "code"),
    [
        ("missing_report", "RUN_REPORT_MISSING"),
        ("digest", "RUN_REPORT_DIGEST_MISMATCH"),
        ("query", "RUN_STATE_INVALID"),
        ("incomplete", "RUN_STATE_INVALID"),
        ("different_report", "RUN_STATE_INVALID"),
    ],
)
def test_completed_restore_fails_closed(tmp_path, mutation, code):
    store = make_store(tmp_path)
    report, state, content = write_completed_files(tmp_path)
    store.create_running(RUN_ID, "query", QUERY)
    store.mark_completed(
        RUN_ID,
        "query",
        query=QUERY,
        report_path=report,
        state_path=state,
        completed_paragraphs=1,
        total_paragraphs=1,
    )
    if mutation == "missing_report":
        report.unlink()
    elif mutation == "digest":
        report.write_text("changed", encoding="utf-8")
    else:
        data = json.loads(state.read_text(encoding="utf-8"))
        if mutation == "query":
            data["query"] = "other"
        elif mutation == "incomplete":
            data["is_completed"] = False
        else:
            data["final_report"] = "other"
        state.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(RunStateError) as exc_info:
        store.restore_completed(
            RUN_ID,
            "query",
            query=QUERY,
            output_dir=tmp_path / "query_engine_streamlit_reports",
            state_loader=load_state,
        )
    assert exc_info.value.code == code


def test_restore_rejects_paths_outside_engine_output(tmp_path):
    store = make_store(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    report = outside / "report.md"
    state = outside / "state.json"
    report.write_text("# wrong", encoding="utf-8")
    state.write_text("{}", encoding="utf-8")
    store.create_running(RUN_ID, "query", QUERY)
    store.mark_completed(RUN_ID, "query", query=QUERY, report_path=report, state_path=state)

    with pytest.raises(RunStateError) as exc_info:
        store.restore_completed(
            RUN_ID,
            "query",
            query=QUERY,
            output_dir=tmp_path / "query_engine_streamlit_reports",
            state_loader=load_state,
        )
    assert exc_info.value.code == "RUN_MANIFEST_INVALID"


def test_failed_and_incomplete_manifests_never_restore(tmp_path):
    store = make_store(tmp_path)
    store.create_running(RUN_ID, "media", QUERY)
    with pytest.raises(RunStateError) as running:
        store.restore_completed(
            RUN_ID, "media", query=QUERY,
            output_dir=tmp_path / "media_engine_streamlit_reports", state_loader=load_state,
        )
    assert running.value.code == "RUN_INCOMPLETE"

    store.mark_failed(RUN_ID, "media", query=QUERY, error_code="MODEL_FAILED", error_message="safe")
    with pytest.raises(RunStateError) as failed:
        store.restore_completed(
            RUN_ID, "media", query=QUERY,
            output_dir=tmp_path / "media_engine_streamlit_reports", state_loader=load_state,
        )
    assert failed.value.code == "MODEL_FAILED"


def test_run_scoped_keys_and_action_decisions():
    session = {}
    assert execution_key("query", RUN_ID) != execution_key("media", RUN_ID)
    assert view_key("query", RUN_ID) != view_key("query", "20260825_other")
    assert decide_run_action(session, None, "query", RUN_ID, QUERY, True) == "start"
    assert decide_run_action(session, None, "query", RUN_ID, QUERY, False) == "wait"
    session[execution_key("query", RUN_ID)] = True
    assert decide_run_action(session, None, "query", RUN_ID, QUERY, True) == "status"
    session[view_key("query", RUN_ID)] = {"status": "completed"}
    assert decide_run_action(session, None, "query", RUN_ID, QUERY, True) == "display"

    running = RunManifest.running(RUN_ID, "query", QUERY)
    completed = running.completed(
        report_path="query_engine_streamlit_reports/r.md",
        state_path="query_engine_streamlit_reports/s.json",
        content_digest="a" * 64,
    )
    assert decide_run_action({}, running, "query", RUN_ID, QUERY, True) == "status"
    assert decide_run_action({}, completed, "query", RUN_ID, QUERY, False) == "recover"


def test_one_run_id_restores_all_three_real_engine_states(tmp_path):
    from InsightEngine.state import State as InsightState
    from MediaEngine.state import State as MediaState
    from QueryEngine.state import State as QueryState

    store = make_store(tmp_path)
    for engine, state_class in (
        ("query", QueryState),
        ("media", MediaState),
        ("insight", InsightState),
    ):
        output = tmp_path / f"{engine}_engine_streamlit_reports"
        output.mkdir()
        report = output / "report.md"
        state_path = output / "state.json"
        content = f"# {engine}\n\n同一任务精确恢复。\n"
        report.write_bytes(content.encode("utf-8"))
        state = state_class(query=QUERY, final_report=content)
        state.mark_completed()
        state.save_to_file(str(state_path))
        store.create_running(RUN_ID, engine, QUERY)
        store.mark_completed(
            RUN_ID, engine, query=QUERY,
            report_path=report, state_path=state_path,
        )

        restored = store.restore_completed(
            RUN_ID, engine, query=QUERY, output_dir=output,
            state_loader=state_class.load_from_file,
        )
        assert restored.report_content == content
        assert restored.state.query == QUERY
        assert restored.state.is_completed is True
