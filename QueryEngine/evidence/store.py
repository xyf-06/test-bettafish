from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List

from .models import AuditResult, Claim, EvidenceRecord


class JobArtifactStore:
    def __init__(self, project_root: Path, job_id: str, artifact_dir: Path | None = None):
        self.project_root = Path(project_root).resolve()
        self.job_id = job_id
        requested = artifact_dir or self.project_root / ".mcp_jobs" / job_id
        self.artifact_dir = Path(requested).resolve()
        expected_dir = (self.project_root / ".mcp_jobs" / job_id).resolve()
        if self.artifact_dir != expected_dir:
            raise ValueError("artifact directory must match .mcp_jobs/<job_id>")
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self.evidence_path = self.artifact_dir / "evidence.json"
        self.claims_path = self.artifact_dir / "claims.json"
        self.validation_path = self.artifact_dir / "validation.json"
        self.state_path = self.artifact_dir / "state.json"
        self.report_path = self.artifact_dir / "report.md"
        self.events_path = self.artifact_dir / "collector-events.jsonl"

    @classmethod
    def from_environment(cls, project_root: Path) -> "JobArtifactStore":
        job_id = os.getenv("BETTAFISH_JOB_ID") or f"sync_{uuid.uuid4().hex[:12]}"
        raw_dir = os.getenv("BETTAFISH_ARTIFACT_DIR")
        return cls(project_root, job_id, Path(raw_dir) if raw_dir else None)

    def assert_owned(self, path: Path) -> Path:
        resolved = Path(path).resolve()
        if resolved != self.artifact_dir and self.artifact_dir not in resolved.parents:
            raise ValueError("path is outside artifact directory")
        return resolved

    def _write_json(self, path: Path, payload: Dict[str, Any]) -> None:
        self._write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))

    def _write_text(self, path: Path, content: str) -> None:
        owned = self.assert_owned(path)
        fd, temp_name = tempfile.mkstemp(prefix=f".{owned.name}.", suffix=".tmp", dir=self.artifact_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, owned)
        finally:
            try:
                Path(temp_name).unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

    def write_evidence(self, records: Iterable[EvidenceRecord]) -> None:
        values = list(records)
        if any(item.job_id != self.job_id for item in values):
            raise ValueError("cross-job evidence rejected")
        self._write_json(self.evidence_path, {"job_id": self.job_id, "records": [item.to_dict() for item in values]})

    def write_claims(self, claims: Iterable[Claim]) -> None:
        values = list(claims)
        if any(item.job_id != self.job_id for item in values):
            raise ValueError("cross-job claims rejected")
        self._write_json(self.claims_path, {"job_id": self.job_id, "claims": [item.to_dict() for item in values]})

    def write_validation(
        self,
        result: AuditResult,
        quality_status: str,
        warnings: List[str],
        llm_metadata: List[Dict[str, Any]] | None = None,
    ) -> None:
        self._write_json(
            self.validation_path,
            {
                "job_id": self.job_id,
                "quality_status": quality_status,
                "warnings": warnings,
                "audit": result.to_dict(),
                "llm_metadata": list(llm_metadata or []),
            },
        )

    def write_report(self, report: str) -> Path:
        owned = self.assert_owned(self.report_path)
        self._write_text(owned, report)
        return owned

    def write_state(self, state: Any) -> Path:
        """Persist the terminal Query Engine state atomically in this job."""
        payload = state.to_dict() if hasattr(state, "to_dict") else dict(state)
        self._write_json(self.state_path, payload)
        return self.state_path

    def append_event(self, event: Dict[str, Any]) -> None:
        owned = self.assert_owned(self.events_path)
        with owned.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({**event, "job_id": self.job_id}, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
