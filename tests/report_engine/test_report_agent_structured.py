from pathlib import Path

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.state import ReportState
from tests.report_engine.agent_fixtures import CUSTOM_TEMPLATE


pytest_plugins = ["tests.report_engine.agent_fixtures"]


def generate(agent, *, save_report=True, progress_callback=None, task_id=""):
    return agent.generate_report(
        "麦当劳8月新品内容以及大众反馈",
        ["查询证据", "媒体证据", "# 用户反馈\n用户反馈证据"],
        "forum evidence",
        custom_template=CUSTOM_TEMPLATE,
        save_report=save_report,
        task_id=task_id,
        progress_callback=progress_callback,
    )


def test_structured_agent_publishes_only_after_all_required_sections(
    agent_factory, complete_script
):
    agent = agent_factory(complete_script)

    result = generate(agent, task_id="run-123")

    report_path = Path(result["report_filepath"])
    state_path = Path(result["state_filepath"])
    assert report_path.is_file() and state_path.is_file()
    assert agent.state.task_id == "run-123"
    assert agent.state.status == "completed"
    assert agent.state.render_status == "validated"
    assert agent.state.integrity_validated is True
    assert result["html_content"].rstrip().lower().endswith("</html>")
    assert "年龄分布" not in result["html_content"]
    assert result["content_digest"]
    assert ReportState.load_from_file(state_path).status == "completed"


def test_required_section_failure_creates_no_html_or_formal_file(
    agent_factory, failing_script, tmp_path
):
    agent = agent_factory(failing_script, output_dir=tmp_path)

    with pytest.raises(ReportEngineError) as exc_info:
        generate(agent)

    assert exc_info.value.code == "REQUIRED_SECTION_FAILED"
    assert agent.state.status == "failed"
    assert agent.state.html_content == ""
    assert list(tmp_path.glob("final_report_*.html")) == []


def test_mark_completed_failure_removes_new_report_and_state_artifacts(
    agent_factory, complete_script, tmp_path, monkeypatch
):
    agent = agent_factory(complete_script, output_dir=tmp_path)

    def fail_mark_completed(self, _report_path):
        raise RuntimeError("mark completed failed")

    monkeypatch.setattr(ReportState, "mark_completed", fail_mark_completed)

    with pytest.raises(ReportEngineError) as raised:
        generate(agent, task_id="mark-completed-failure")

    assert raised.value.code == "RUNTIME_FAILURE"
    assert list(tmp_path.glob("final_report_*.html")) == []
    assert list(tmp_path.glob("report_state_*.json")) == []


def test_save_false_returns_validated_html_without_file_completion(
    agent_factory, complete_script, tmp_path
):
    agent = agent_factory(complete_script, output_dir=tmp_path)

    result = generate(agent, save_report=False)

    assert result["html_content"].startswith("<!DOCTYPE html>")
    assert agent.state.status == "validated"
    assert agent.state.final_report_path == ""
    assert "report_filepath" not in result
    assert list(tmp_path.glob("final_report_*.html")) == []


def test_progress_events_are_safe_counts_and_section_ids_only(
    agent_factory, complete_script
):
    events = []
    agent = agent_factory(complete_script)

    generate(agent, progress_callback=events.append)

    assert events
    assert set(events[-1]) == {
        "section_id",
        "status",
        "applicable_section_count",
        "validated_section_count",
        "omitted_section_count",
    }
    assert "用户反馈证据" not in repr(events)


def test_state_save_failure_removes_only_new_unique_report(
    agent_factory, complete_script, tmp_path, monkeypatch
):
    prior = tmp_path / "final_report_prior.html"
    prior.write_text("prior", encoding="utf-8")
    agent = agent_factory(complete_script, output_dir=tmp_path)

    def fail_save(_self, _path):
        raise OSError("state write failed")

    monkeypatch.setattr(ReportState, "save_to_file", fail_save)
    with pytest.raises(ReportEngineError) as raised:
        generate(agent)

    assert raised.value.code == "RUNTIME_FAILURE"
    assert prior.read_text(encoding="utf-8") == "prior"
    assert list(tmp_path.glob("final_report_*.html")) == [prior]


def test_publication_paths_are_unique(agent_factory, complete_script):
    first = agent_factory(list(complete_script))
    second = agent_factory(list(complete_script))

    first_result = generate(first)
    second_result = generate(second)

    assert first_result["report_filepath"] != second_result["report_filepath"]


def test_production_orchestration_does_not_call_legacy_html_path(
    agent_factory, complete_script, monkeypatch
):
    agent = agent_factory(complete_script)
    monkeypatch.setattr(
        agent,
        "_generate_html_report",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("legacy HTML path called")
        ),
    )
    monkeypatch.setattr(
        agent,
        "_save_report",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("legacy save path called")
        ),
    )

    generate(agent)
