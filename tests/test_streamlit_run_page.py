import json
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from types import SimpleNamespace

from SingleEngineApp.run_page import AnalysisResult, coordinate_run
from SingleEngineApp.run_state import RunManifestStore, execution_key, view_key


RUN_ID = "20260825_140000_ab12cd"
QUERY = "页面状态恢复测试"


def state_loader(path):
    return SimpleNamespace(**json.loads(Path(path).read_text(encoding="utf-8")))


def completed_analysis(tmp_path, engine, calls):
    def analyze():
        calls.append(engine)
        output = tmp_path / f"{engine}_engine_streamlit_reports"
        output.mkdir(parents=True, exist_ok=True)
        report = output / "report.md"
        state = output / "state.json"
        content = f"# {engine}\n\n恢复内容\n"
        report.write_bytes(content.encode("utf-8"))
        state.write_text(
            json.dumps(
                {"query": QUERY, "is_completed": True, "final_report": content},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return AnalysisResult(
            report_content=content,
            state=state_loader(state),
            report_path=str(report),
            state_path=str(state),
        )

    return analyze


def coordinate(tmp_path, session, *, engine="query", auto_search=True, analyze=None):
    rendered = []
    statuses = []
    result = coordinate_run(
        session=session,
        store=RunManifestStore(tmp_path),
        engine=engine,
        run_id=RUN_ID,
        query=QUERY,
        auto_search=auto_search,
        output_dir=tmp_path / f"{engine}_engine_streamlit_reports",
        state_loader=state_loader,
        analyze=analyze or (lambda: (_ for _ in ()).throw(AssertionError("analysis forbidden"))),
        render=lambda report, state: rendered.append((report, state)),
        show_status=lambda code, message: statuses.append((code, message)),
    )
    return result, rendered, statuses


def test_first_execution_persists_completed_view_and_renders(tmp_path):
    session = {}
    calls = []

    result, rendered, statuses = coordinate(
        tmp_path, session, analyze=completed_analysis(tmp_path, "query", calls)
    )

    assert result == "completed"
    assert calls == ["query"]
    assert len(rendered) == 1
    assert statuses == []
    assert session[execution_key("query", RUN_ID)] is True
    assert session[view_key("query", RUN_ID)]["status"] == "completed"
    assert RunManifestStore(tmp_path).load(RUN_ID, "query").status == "completed"


def test_plain_rerun_displays_session_view_without_analysis(tmp_path):
    session = {}
    calls = []
    coordinate(tmp_path, session, analyze=completed_analysis(tmp_path, "query", calls))

    result, rendered, statuses = coordinate(tmp_path, session)

    assert result == "displayed"
    assert calls == ["query"]
    assert len(rendered) == 1
    assert statuses == []


def test_empty_session_recovers_exact_completed_manifest(tmp_path):
    original_session = {}
    calls = []
    coordinate(tmp_path, original_session, analyze=completed_analysis(tmp_path, "query", calls))

    fresh_session = {}
    result, rendered, statuses = coordinate(tmp_path, fresh_session, auto_search=False)

    assert result == "recovered"
    assert calls == ["query"]
    assert rendered[0][0].startswith("# query")
    assert fresh_session[view_key("query", RUN_ID)]["status"] == "completed"
    assert statuses == []


def test_running_manifest_never_implicitly_restarts(tmp_path):
    store = RunManifestStore(tmp_path)
    store.create_running(RUN_ID, "media", QUERY)

    result, rendered, statuses = coordinate(tmp_path, {}, engine="media", auto_search=True)

    assert result == "status"
    assert rendered == []
    assert statuses[0][0] == "RUN_INCOMPLETE"


def test_concurrent_controller_loser_does_not_fail_winner_manifest(tmp_path):
    initial_loads = threading.Barrier(2)
    analysis_started = threading.Event()
    release_analysis = threading.Event()

    class SynchronizedStore(RunManifestStore):
        def __init__(self, project_root):
            super().__init__(project_root)
            self._initial_load = True

        def load(self, run_id, engine):
            manifest = super().load(run_id, engine)
            if self._initial_load:
                self._initial_load = False
                assert manifest is None
                initial_loads.wait(5)
            return manifest

    def analyze():
        analysis_started.set()
        assert release_analysis.wait(5)
        return completed_analysis(tmp_path, "query", [])()

    def run_controller():
        return coordinate_run(
            session={},
            store=SynchronizedStore(tmp_path),
            engine="query",
            run_id=RUN_ID,
            query=QUERY,
            auto_search=True,
            output_dir=tmp_path / "query_engine_streamlit_reports",
            state_loader=state_loader,
            analyze=analyze,
            render=lambda *_args: None,
            show_status=lambda *_args: None,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_controller), pool.submit(run_controller)]
        assert analysis_started.wait(5)
        done, _ = wait(futures, timeout=5, return_when=FIRST_COMPLETED)
        assert len(done) == 1
        assert RunManifestStore(tmp_path).load(RUN_ID, "query").status == "running"
        release_analysis.set()
        outcomes = [future.result(timeout=5) for future in futures]

    assert sorted(outcomes) == ["completed", "failed"]
    assert RunManifestStore(tmp_path).load(RUN_ID, "query").status == "completed"


def test_failed_manifest_never_implicitly_restarts(tmp_path):
    store = RunManifestStore(tmp_path)
    store.create_running(RUN_ID, "insight", QUERY)
    store.mark_failed(
        RUN_ID, "insight", query=QUERY,
        error_code="MODEL_FAILED", error_message="模型输出无效",
    )

    result, rendered, statuses = coordinate(tmp_path, {}, engine="insight", auto_search=True)

    assert result == "status"
    assert rendered == []
    assert statuses == [("MODEL_FAILED", "模型输出无效")]


def test_failed_analysis_is_recorded_and_not_raised_to_trigger_rerun(tmp_path):
    def fail():
        raise RuntimeError("secret provider response")

    result, rendered, statuses = coordinate(tmp_path, {}, analyze=fail)

    assert result == "failed"
    assert rendered == []
    assert statuses == [("RUN_FAILED", "分析任务失败")]
    manifest = RunManifestStore(tmp_path).load(RUN_ID, "query")
    assert manifest.status == "failed"
    assert "secret" not in manifest.error_message


def test_new_run_id_uses_independent_session_keys(tmp_path):
    first_session = {}
    first_calls = []
    coordinate(tmp_path, first_session, analyze=completed_analysis(tmp_path, "query", first_calls))
    second_run = "20260825_140001_ef34ab"
    second_calls = []
    rendered = []

    result = coordinate_run(
        session=first_session,
        store=RunManifestStore(tmp_path),
        engine="query",
        run_id=second_run,
        query=QUERY,
        auto_search=True,
        output_dir=tmp_path / "query_engine_streamlit_reports",
        state_loader=state_loader,
        analyze=completed_analysis(tmp_path, "query", second_calls),
        render=lambda report, state: rendered.append(report),
        show_status=lambda *_args: None,
    )

    assert result == "completed"
    assert first_calls == ["query"]
    assert second_calls == ["query"]
    assert view_key("query", RUN_ID) in first_session
    assert view_key("query", second_run) in first_session


def test_all_three_streamlit_pages_use_shared_run_controller():
    root = Path(__file__).resolve().parents[1]
    pages = {
        "query": root / "SingleEngineApp" / "query_engine_streamlit_app.py",
        "media": root / "SingleEngineApp" / "media_engine_streamlit_app.py",
        "insight": root / "SingleEngineApp" / "insight_engine_streamlit_app.py",
    }
    for engine, path in pages.items():
        source = path.read_text(encoding="utf-8")
        assert "from SingleEngineApp.run_page import AnalysisResult, coordinate_run" in source
        assert "from SingleEngineApp.run_state import RunManifestStore" in source
        assert "coordinate_run(" in source
        assert f'engine="{engine}"' in source
        assert "State.load_from_file" in source
        assert '"auto_search_executed"' not in source
        assert "display_results(state, final_report)" in source


def test_insight_page_runs_research_once_without_repeating_paragraph_loop():
    path = (
        Path(__file__).resolve().parents[1]
        / "SingleEngineApp"
        / "insight_engine_streamlit_app.py"
    )
    source = path.read_text(encoding="utf-8")
    assert "agent.research(query, save_report=False)" in source
    assert "agent._initial_search_and_summary" not in source
    assert "agent._reflection_loop" not in source
    assert source.count("agent._generate_final_report()") == 0
