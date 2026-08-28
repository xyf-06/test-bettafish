from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    job_id: str
    source_type: str
    platform: str
    url: str
    canonical_url: str
    title: str
    published_at: Optional[str]
    collected_at: str
    content: str
    content_hash: str
    relevance: Optional[float]
    accessibility: str
    author_type: str
    audience_class: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvidenceRecord":
        return cls(**data)


@dataclass(frozen=True)
class Claim:
    claim_id: str
    job_id: str
    category: str
    statement: str
    evidence_ids: List[str]
    confidence: float
    status: str
    reason: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Claim":
        return cls(**data)

    @classmethod
    def from_proposal(cls, job_id: str, ordinal: int, payload: Dict[str, Any]) -> "Claim":
        return cls(
            claim_id=f"cl_{ordinal:04d}",
            job_id=job_id,
            category=str(payload.get("category", "other")),
            statement=str(payload.get("statement", "")).strip(),
            evidence_ids=[str(value) for value in payload.get("evidence_ids", [])],
            confidence=max(0.0, min(1.0, float(payload.get("confidence", 0.0)))),
            status="proposed",
            reason="awaiting deterministic verification",
            metadata=dict(payload.get("metadata", {})),
        )


@dataclass(frozen=True)
class AuditIssue:
    code: str
    message: str
    claim_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AuditResult:
    passed: bool
    issues: List[AuditIssue] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {"passed": self.passed, "issues": [item.to_dict() for item in self.issues]}


@dataclass(frozen=True)
class PipelineResult:
    report: str
    report_path: str
    artifact_dir: str
    evidence_path: str
    claims_path: str
    validation_path: str
    quality_status: str
    warnings: List[str]
    state_path: Optional[str] = None
