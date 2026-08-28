from pathlib import Path
from types import SimpleNamespace

import pytest

from InsightEngine.agent import DeepSearchAgent as InsightAgent
from InsightEngine.state import State as InsightState
from MediaEngine.agent import DeepSearchAgent as MediaAgent
from MediaEngine.state import State as MediaState
from QueryEngine.agent import DeepSearchAgent as QueryAgent
from QueryEngine.state import State as QueryState


REPORT = "# 页面恢复测试\n\n这是已完成报告。\n"
QUERY = "页面恢复测试任务"


@pytest.mark.parametrize(
    ("engine_class", "state_class", "output_name"),
    [
        (QueryAgent, QueryState, "query_engine_streamlit_reports"),
        (MediaAgent, MediaState, "media_engine_streamlit_reports"),
        (InsightAgent, InsightState, "insight_engine_streamlit_reports"),
    ],
)
def test_save_report_returns_exact_report_and_state_paths(
    tmp_path, monkeypatch, engine_class, state_class, output_name
):
    monkeypatch.chdir(tmp_path)
    agent = object.__new__(engine_class)
    agent.config = SimpleNamespace(
        OUTPUT_DIR=output_name,
        SAVE_INTERMEDIATE_STATES=True,
    )
    Path(output_name).mkdir(parents=True)
    agent.state = state_class(query=QUERY, final_report=REPORT)
    agent.state.mark_completed()
    if engine_class is InsightAgent:
        agent.last_report_path = None
        agent._emit_progress = lambda *_args, **_kwargs: None

    result = agent._save_report(REPORT)

    assert set(result) == {"report_path", "state_path"}
    assert result["report_path"].startswith(f"{output_name}/deep_search_report_")
    assert result["state_path"].startswith(f"{output_name}/state_")
    report_path = tmp_path / result["report_path"]
    state_path = tmp_path / result["state_path"]
    assert report_path.read_bytes() == REPORT.encode("utf-8")
    assert report_path.read_text(encoding="utf-8") == REPORT
    loaded = state_class.load_from_file(str(state_path))
    assert loaded.query == QUERY
    assert loaded.is_completed is True
    assert loaded.final_report == REPORT


@pytest.mark.parametrize(
    ("engine_class", "state_class", "output_name"),
    [
        (QueryAgent, QueryState, "query_engine_streamlit_reports"),
        (MediaAgent, MediaState, "media_engine_streamlit_reports"),
        (InsightAgent, InsightState, "insight_engine_streamlit_reports"),
    ],
)
def test_save_report_without_state_is_explicitly_not_recoverable(
    tmp_path, monkeypatch, engine_class, state_class, output_name
):
    monkeypatch.chdir(tmp_path)
    agent = object.__new__(engine_class)
    agent.config = SimpleNamespace(
        OUTPUT_DIR=output_name,
        SAVE_INTERMEDIATE_STATES=False,
    )
    Path(output_name).mkdir(parents=True)
    agent.state = state_class(query=QUERY, final_report=REPORT)
    agent.state.mark_completed()
    if engine_class is InsightAgent:
        agent.last_report_path = None
        agent._emit_progress = lambda *_args, **_kwargs: None

    result = agent._save_report(REPORT)

    assert Path(result["report_path"]).is_file()
    assert result["state_path"] is None
