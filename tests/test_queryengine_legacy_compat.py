from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from QueryEngine.agent import DeepSearchAgent
from QueryEngine.state import State
from SingleEngineApp import query_engine_streamlit_app as query_page


REPORT = "# Legacy QueryEngine report\n\nVerified legacy output.\n"
QUERY = "legacy compatibility test"


def _legacy_agent(tmp_path: Path) -> DeepSearchAgent:
    (tmp_path / "query_engine_streamlit_reports").mkdir()
    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(
        OUTPUT_DIR="query_engine_streamlit_reports",
        SAVE_INTERMEDIATE_STATES=True,
    )
    agent.state = State()

    def generate_structure(query: str) -> None:
        agent.state.query = query
        agent.state.report_title = "Legacy report"
        agent.state.add_paragraph("Overview", "Legacy flow overview")

    def process_paragraphs() -> None:
        paragraph = agent.state.paragraphs[0]
        paragraph.research.latest_summary = "Legacy summary"
        paragraph.research.mark_completed()

    def generate_report() -> str:
        agent.state.final_report = REPORT
        agent.state.mark_completed()
        return REPORT

    agent._generate_report_structure = generate_structure
    agent._process_paragraphs = process_paragraphs
    agent._generate_final_report = generate_report
    return agent


def test_legacy_research_accepts_progress_callback_and_publishes_real_paths(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    agent = _legacy_agent(tmp_path)
    progress = []

    result = agent.research(
        QUERY,
        progress_callback=lambda percent, message: progress.append((percent, message)),
    )

    assert result == REPORT
    assert progress[0][0] == 5
    assert progress[-1][0] == 100
    assert [percent for percent, _message in progress] == sorted(
        percent for percent, _message in progress
    )
    assert agent.last_report_path
    assert agent.last_state_path
    assert (tmp_path / agent.last_report_path).read_text(encoding="utf-8") == REPORT
    assert State.load_from_file(str(tmp_path / agent.last_state_path)).final_report == REPORT
    assert agent.artifact_dir is None
    assert agent.evidence_path is None
    assert agent.claims_path is None
    assert agent.validation_path is None
    assert agent.quality_status == "legacy"


def test_legacy_research_without_save_clears_stale_artifact_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agent = _legacy_agent(tmp_path)
    agent.last_report_path = "stale-report.md"
    agent.last_state_path = "stale-state.json"
    agent.artifact_dir = "stale-artifacts"

    result = agent.research(QUERY, save_report=False)

    assert result == REPORT
    assert agent.last_report_path is None
    assert agent.last_state_path is None
    assert agent.artifact_dir is None
    assert not any((tmp_path / "query_engine_streamlit_reports").iterdir())


def test_legacy_research_accepts_callback_as_second_positional_argument(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    agent = _legacy_agent(tmp_path)
    progress = []

    agent.research(QUERY, lambda percent, message: progress.append((percent, message)))

    assert progress[0][0] == 5
    assert progress[-1][0] == 100
    assert agent.last_report_path is not None


def test_legacy_research_accepts_message_only_progress_callback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agent = _legacy_agent(tmp_path)
    messages = []

    agent.research(QUERY, save_report=False, progress_callback=messages.append)

    assert messages[0] == "正在初始化旧版 QueryEngine 流程..."
    assert messages[-1] == "研究完成"


class _Progress:
    def __init__(self):
        self.values = []

    def progress(self, value):
        self.values.append(value)


class _Status:
    def __init__(self):
        self.values = []

    def text(self, value):
        self.values.append(value)


class _PageStub:
    def __init__(self):
        self.progress_widget = _Progress()
        self.status_widget = _Status()
        self.info_messages = []
        self.subheaders = []
        self.writes = []

    def progress(self, value):
        self.progress_widget.progress(value)
        return self.progress_widget

    def empty(self):
        return self.status_widget

    def info(self, value):
        self.info_messages.append(value)

    def subheader(self, value):
        self.subheaders.append(value)

    def write(self, *values):
        self.writes.append(values)

    def expander(self, _label):
        return nullcontext()


def test_query_page_uses_legacy_report_and_state_paths(monkeypatch):
    page = _PageStub()

    class FakeAgent:
        def __init__(self, _config):
            self.state = State(query=QUERY, final_report=REPORT, is_completed=True)
            self.last_report_path = "query_engine_streamlit_reports/report.md"
            self.last_state_path = "query_engine_streamlit_reports/state.json"
            self.artifact_dir = None

        def research(self, query, save_report=True, progress_callback=None):
            assert query == QUERY
            assert save_report is True
            progress_callback(5, "legacy start")
            progress_callback(50, "legacy search")
            return REPORT

    monkeypatch.setattr(query_page, "st", page)
    monkeypatch.setattr(query_page, "DeepSearchAgent", FakeAgent)

    result = query_page.execute_research(QUERY, SimpleNamespace())

    assert result.report_content == REPORT
    assert result.report_path == "query_engine_streamlit_reports/report.md"
    assert result.state_path == "query_engine_streamlit_reports/state.json"
    assert 50 in page.progress_widget.values
    assert page.progress_widget.values == sorted(page.progress_widget.values)


def test_query_page_forces_state_save_for_run_manifest(monkeypatch):
    monkeypatch.setenv("SAVE_INTERMEDIATE_STATES", "false")
    monkeypatch.setattr(
        query_page,
        "settings",
        SimpleNamespace(
            QUERY_ENGINE_API_KEY="query-key",
            QUERY_ENGINE_BASE_URL="https://example.test/v1",
            QUERY_ENGINE_MODEL_NAME="legacy-model",
            TAVILY_API_KEY="search-key",
        ),
    )

    config = query_page._build_config()

    assert config.SAVE_INTERMEDIATE_STATES is True


def test_query_page_does_not_render_structured_evidence_catalog(tmp_path, monkeypatch):
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(
        '{"records":[{"evidence_id":"ev_forbidden","title":"must not render"}]}',
        encoding="utf-8",
    )
    state = State()
    state.evidence_path = str(evidence_path)
    page = _PageStub()
    monkeypatch.setattr(query_page, "st", page)

    query_page._display_sources(state)

    assert page.info_messages == ["旧版 QueryEngine 流程不生成结构化证据目录。"]
    assert "证据目录" not in page.subheaders
    assert all("ev_forbidden" not in str(values) for values in page.writes)
