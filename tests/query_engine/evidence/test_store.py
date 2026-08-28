import json
from pathlib import Path

import pytest

from QueryEngine.evidence.models import AuditIssue, AuditResult, Claim, EvidenceRecord
from QueryEngine.evidence.store import JobArtifactStore


def _evidence(job_id: str) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id="ev_1",
        job_id=job_id,
        source_type="web",
        platform="example",
        url="https://example.com",
        canonical_url="https://example.com",
        title="Example",
        published_at=None,
        collected_at="2026-08-05T00:00:00Z",
        content="content",
        content_hash="hash",
        relevance=0.8,
        accessibility="public",
        author_type="publisher",
        audience_class="general",
    )


def test_two_jobs_have_distinct_artifact_paths(tmp_path: Path):
    first = JobArtifactStore(tmp_path, "job-a")
    second = JobArtifactStore(tmp_path, "job-b")

    assert first.artifact_dir != second.artifact_dir
    assert first.evidence_path != second.evidence_path
    assert first.artifact_dir.parent == second.artifact_dir.parent


def test_artifact_dir_must_match_job_id(tmp_path: Path):
    with pytest.raises(ValueError, match="artifact directory must match"):
        JobArtifactStore(tmp_path, "job-a", tmp_path / ".mcp_jobs" / "job-b")


def test_from_environment_rejects_mismatched_artifact_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("BETTAFISH_JOB_ID", "job-a")
    monkeypatch.setenv("BETTAFISH_ARTIFACT_DIR", str(tmp_path / ".mcp_jobs" / "job-b"))

    with pytest.raises(ValueError, match="artifact directory must match"):
        JobArtifactStore.from_environment(tmp_path)


def test_write_evidence_writes_job_envelope_atomically(tmp_path: Path):
    store = JobArtifactStore(tmp_path, "job-a")

    store.write_evidence([_evidence("job-a")])

    payload = json.loads(store.evidence_path.read_text(encoding="utf-8"))
    assert payload == {"job_id": "job-a", "records": [_evidence("job-a").to_dict()]}
    assert not list(store.artifact_dir.glob("*.tmp"))
    assert not list(store.artifact_dir.glob(".*.tmp"))


def test_store_rejects_cross_job_and_path_escape_writes(tmp_path: Path):
    store = JobArtifactStore(tmp_path, "job-a")
    claim = Claim("cl_1", "job-b", "fact", "A fact", ["ev_1"], 0.9, "verified", "ok")

    with pytest.raises(ValueError, match="cross-job evidence"):
        store.write_evidence([_evidence("job-b")])
    with pytest.raises(ValueError, match="cross-job claims"):
        store.write_claims([claim])
    with pytest.raises(ValueError, match="outside artifact directory"):
        store.assert_owned(tmp_path / ".mcp_jobs" / "job-b" / "evidence.json")


def test_store_writes_claims_validation_report_and_events(tmp_path: Path):
    store = JobArtifactStore(tmp_path, "job-a")
    claim = Claim("cl_1", "job-a", "fact", "A fact", ["ev_1"], 0.9, "verified", "ok")
    audit = AuditResult(True, [AuditIssue("ok", "fine")])

    store.write_claims([claim])
    store.write_validation(audit, "high", ["minor warning"])
    assert store.write_report("# Report") == store.report_path
    store.append_event({"job_id": "job-b", "event": "collected", "count": 1})

    assert json.loads(store.claims_path.read_text(encoding="utf-8"))["claims"] == [claim.to_dict()]
    assert json.loads(store.validation_path.read_text(encoding="utf-8"))["audit"] == audit.to_dict()
    assert store.report_path.read_text(encoding="utf-8") == "# Report"
    event = json.loads(store.events_path.read_text(encoding="utf-8"))
    assert event["job_id"] == "job-a"
    assert event["event"] == "collected"

