import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.state.state import ReportMetadata, ReportState, SectionRunState


def validated_state(tmp_path: Path) -> tuple[ReportState, Path]:
    report = tmp_path / "report.html"
    report.write_text("<!doctype html><html></html>", encoding="utf-8")
    state = ReportState(
        query="test",
        render_status="validated",
        integrity_validated=True,
        outline_version="1",
        source_catalog_digest="a" * 64,
        dataset_registry_digest="b" * 64,
    )
    state.section_states["4.1"] = SectionRunState(
        section_id="4.1", required=True, status="validated"
    )
    return state, report


def test_report_metadata_is_frozen_validated_and_serializable():
    metadata = ReportMetadata(
        query="test", template_used="builtin", generation_time=1.25,
        timestamp="2026-08-26T10:00:00+08:00",
    )

    assert metadata.to_dict()["generation_time"] == 1.25
    with pytest.raises(FrozenInstanceError):
        metadata.query = "changed"
    with pytest.raises(ValueError):
        ReportMetadata(generation_time=-1)


def test_section_state_rejects_invalid_status_types_and_unsafe_summaries():
    with pytest.raises(ValueError):
        SectionRunState(section_id="4.1", required=True, status="done")
    with pytest.raises((TypeError, ValueError)):
        SectionRunState(section_id="4.1", required=1)
    with pytest.raises(ValueError, match="safe summary"):
        SectionRunState(
            section_id="4.1", required=True,
            result_summary={"source_body": "raw secret evidence"},
        )


def test_nonempty_html_cannot_complete_before_validated_atomic_file(tmp_path):
    state = ReportState(query="test")
    state.section_states["4.1"] = SectionRunState(
        section_id="4.1", required=True, status="validated"
    )
    state.html_content = "<html></html>"

    with pytest.raises(ReportEngineError) as exc_info:
        state.mark_completed(tmp_path / "missing.html")

    assert exc_info.value.code == "HTML_ASSEMBLY_INVALID"
    assert state.status != "completed"


def test_completion_requires_nonempty_formal_file_and_clears_temporary_path(tmp_path):
    state, report = validated_state(tmp_path)
    state.temporary_report_path = str(tmp_path / ".report.tmp")
    with pytest.raises(ReportEngineError):
        state.mark_completed(report)

    state.temporary_report_path = ""
    state.render_status = "pending"
    state.integrity_validated = False
    report.write_bytes(b"")
    state.mark_rendering()
    state.mark_render_validated()
    with pytest.raises(ReportEngineError):
        state.mark_completed(report)

    report.write_text("complete", encoding="utf-8")
    state.mark_completed(report)

    assert state.status == "completed"
    assert state.final_report_path == str(report.resolve())
    assert state.temporary_report_path == ""
    assert state.get_progress() == 100.0


def test_required_section_failure_blocks_completion(tmp_path):
    state, report = validated_state(tmp_path)
    state.section_states["4.1"] = SectionRunState(
        section_id="4.1", required=True, status="failed"
    )

    with pytest.raises(ReportEngineError):
        state.mark_completed(report)


def test_failed_progress_retains_achieved_section_and_render_work():
    state = ReportState(query="test", outline_version="1")
    state.section_states = {
        "1": SectionRunState("1", True, "validated"),
        "2": SectionRunState("2", False, "not_applicable"),
        "3": SectionRunState("3", True, "generating"),
    }
    before_failure = state.get_progress()

    state.mark_failed("REQUIRED_SECTION_FAILED")

    assert state.get_progress() == before_failure


def test_versioned_state_round_trip_preserves_audit_fields_without_html(tmp_path):
    state = ReportState(
        query="test", generation_mode="structured_sections", outline_version="1",
        source_catalog_digest="a" * 64, dataset_registry_digest="b" * 64,
        metadata=ReportMetadata(query="test", template_used="builtin"),
    )
    state.html_content = "<html>must not persist</html>"
    state.section_states["4.1"] = SectionRunState(
        section_id="4.1", required=True, status="validated", attempts=2,
        finish_reason="stop", input_tokens=100, output_tokens=30,
        error_code=None, result_summary={"block_count": 2},
    )
    path = tmp_path / "state.json"

    state.save_to_file(path)
    loaded = ReportState.load_from_file(path)

    assert loaded.schema_version == 2
    assert loaded.section_states["4.1"].attempts == 2
    assert loaded.html_content == ""
    assert path.read_bytes() == json.dumps(
        state.to_dict(), ensure_ascii=False, indent=2, sort_keys=True,
    ).encode("utf-8")


@pytest.mark.parametrize("mutation", ("old_schema", "extra_key", "bad_digest", "key_mismatch"))
def test_load_rejects_old_or_tampered_state(tmp_path, mutation):
    state = ReportState(
        query="test", outline_version="1",
        source_catalog_digest="a" * 64, dataset_registry_digest="b" * 64,
    )
    state.section_states["4.1"] = SectionRunState("4.1", True, "validated")
    raw = state.to_dict()
    if mutation == "old_schema":
        raw["schema_version"] = 1
    elif mutation == "extra_key":
        raw["raw_candidate"] = "forged"
    elif mutation == "bad_digest":
        raw["source_catalog_digest"] = "not-a-digest"
    else:
        raw["section_states"]["4.1"]["section_id"] = "9.9"
    path = tmp_path / "tampered.json"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ReportEngineError) as raised:
        ReportState.load_from_file(path)

    assert raised.value.code == "STATE_RERUN_REQUIRED"


def test_atomic_save_failure_preserves_existing_state_and_cleans_temp(tmp_path, monkeypatch):
    destination = tmp_path / "state.json"
    destination.write_bytes(b"existing")
    state = ReportState(query="test")

    def fail_replace(_source, _destination):
        raise OSError("replace failed")

    monkeypatch.setattr("ReportEngine.state.state.os.replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        state.save_to_file(destination)

    assert destination.read_bytes() == b"existing"
    assert list(tmp_path.glob(".state.json.*.tmp")) == []


def test_generated_task_ids_are_unique():
    assert ReportState().task_id != ReportState().task_id
