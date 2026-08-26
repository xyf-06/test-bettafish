"""Versioned, fail-closed state for structured report generation."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict
import uuid

from ..errors import ReportEngineError


_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_SECTION_STATUSES = frozenset(
    {"pending", "not_applicable", "generating", "validated", "failed"}
)
_REPORT_STATUSES = frozenset({"pending", "processing", "validated", "completed", "failed"})
_RENDER_STATUSES = frozenset({"pending", "rendering", "validated", "failed"})
_SENSITIVE_SUMMARY_KEYS = (
    "candidate", "prompt", "source_body", "source_text", "raw_", "secret", "credential"
)


def _require_exact_type(value: Any, expected: type, name: str) -> None:
    if type(value) is not expected:
        raise TypeError(f"{name} must be {expected.__name__}")


def _require_text(value: Any, name: str, *, allow_empty: bool = True) -> None:
    _require_exact_type(value, str, name)
    if not allow_empty and not value.strip():
        raise ValueError(f"{name} must not be empty")
    if "\x00" in value:
        raise ValueError(f"{name} contains invalid characters")


def _validate_digest(value: Any, name: str) -> None:
    _require_text(value, name)
    if value and _DIGEST_RE.fullmatch(value) is None:
        raise ValueError(f"{name} must be an SHA-256 digest")


def _safe_summary(value: Any, *, key: str = "result_summary", depth: int = 0) -> Any:
    if depth > 4:
        raise ValueError("result_summary exceeds safe summary depth")
    if value is None or type(value) in {bool, int, str}:
        if isinstance(value, str) and len(value) > 512:
            raise ValueError("result_summary contains oversized text")
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("result_summary contains a non-finite number")
        return value
    if type(value) is list:
        if len(value) > 100:
            raise ValueError("result_summary contains too many values")
        return [_safe_summary(item, depth=depth + 1) for item in value]
    if type(value) is dict:
        if len(value) > 50:
            raise ValueError("result_summary contains too many fields")
        safe: Dict[str, Any] = {}
        for item_key, item_value in value.items():
            _require_text(item_key, "result_summary key", allow_empty=False)
            normalized = item_key.casefold()
            if any(fragment in normalized for fragment in _SENSITIVE_SUMMARY_KEYS):
                raise ValueError("result_summary must contain only safe summary fields")
            safe[item_key] = _safe_summary(item_value, key=item_key, depth=depth + 1)
        return safe
    raise TypeError(f"{key} contains a non-JSON-safe value")


@dataclass(frozen=True)
class ReportMetadata:
    """Small immutable metadata safe to persist at process boundaries."""

    query: str = ""
    template_used: str = ""
    generation_time: float = 0.0
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def __post_init__(self) -> None:
        _require_text(self.query, "metadata.query")
        _require_text(self.template_used, "metadata.template_used")
        if type(self.generation_time) not in {int, float}:
            raise TypeError("metadata.generation_time must be numeric")
        if not math.isfinite(float(self.generation_time)) or self.generation_time < 0:
            raise ValueError("metadata.generation_time must be finite and non-negative")
        _require_text(self.timestamp, "metadata.timestamp", allow_empty=False)
        try:
            datetime.fromisoformat(self.timestamp)
        except ValueError as exc:
            raise ValueError("metadata.timestamp must be ISO-8601") from exc

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query": self.query,
            "template_used": self.template_used,
            "generation_time": float(self.generation_time),
            "timestamp": self.timestamp,
        }


@dataclass
class SectionRunState:
    """Persistable per-section decisions and bounded generation statistics."""

    section_id: str
    required: bool
    status: str = "pending"
    attempts: int = 0
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    error_code: str | None = None
    result_summary: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.validate()
        self.result_summary = deepcopy(_safe_summary(self.result_summary))

    def validate(self) -> None:
        _require_text(self.section_id, "section_id", allow_empty=False)
        _require_exact_type(self.required, bool, "required")
        _require_text(self.status, "status", allow_empty=False)
        if self.status not in _SECTION_STATUSES:
            raise ValueError(f"invalid section status: {self.status}")
        _require_exact_type(self.attempts, int, "attempts")
        if self.attempts < 0:
            raise ValueError("attempts must be non-negative")
        for name in ("input_tokens", "output_tokens"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{name} must be a non-negative integer or None")
        for name in ("finish_reason", "error_code"):
            value = getattr(self, name)
            if value is not None:
                _require_text(value, name, allow_empty=False)
        _safe_summary(self.result_summary)

    def to_dict(self) -> Dict[str, Any]:
        self.validate()
        value = asdict(self)
        value["result_summary"] = deepcopy(_safe_summary(self.result_summary))
        return value


@dataclass
class ReportState:
    """Schema-v2 report lifecycle state with explicit publication guards."""

    schema_version: int = 2
    task_id: str = ""
    query: str = ""
    status: str = "pending"
    generation_mode: str = "structured_sections"
    outline_version: str = ""
    source_catalog_digest: str = ""
    dataset_registry_digest: str = ""
    section_states: Dict[str, SectionRunState] = field(default_factory=dict)
    render_status: str = "pending"
    integrity_validated: bool = False
    error_code: str = ""
    validation_errors: list[Dict[str, str]] = field(default_factory=list)
    temporary_report_path: str = ""
    final_report_path: str = ""
    html_content: str = field(default="", repr=False)
    metadata: ReportMetadata = field(default_factory=ReportMetadata)
    _progress_floor: float = field(default=0.0, init=False, repr=False, compare=False)

    _SERIALIZED_KEYS = frozenset(
        {
            "schema_version", "task_id", "query", "status", "progress",
            "generation_mode", "outline_version", "source_catalog_digest",
            "dataset_registry_digest", "section_states", "render_status",
            "integrity_validated", "error_code", "validation_errors",
            "temporary_report_path", "final_report_path", "metadata",
        }
    )

    def __post_init__(self) -> None:
        if not self.task_id:
            self.task_id = (
                f"report_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')}"
                f"_{uuid.uuid4().hex}"
            )
        if not self.metadata.query and self.query:
            self.metadata = ReportMetadata(
                query=self.query,
                template_used=self.metadata.template_used,
                generation_time=self.metadata.generation_time,
                timestamp=self.metadata.timestamp,
            )
        self._validate()

    def _invalid_transition(self, message: str) -> ReportEngineError:
        return ReportEngineError("INVALID_STATE_TRANSITION", message)

    def _validate(self) -> None:
        _require_exact_type(self.schema_version, int, "schema_version")
        if self.schema_version != 2:
            raise ValueError("schema_version must be 2")
        for name in (
            "task_id", "query", "status", "generation_mode", "outline_version",
            "error_code", "temporary_report_path", "final_report_path", "html_content",
        ):
            _require_text(
                getattr(self, name), name,
                allow_empty=name not in {"task_id", "status", "generation_mode"},
            )
        if self.status not in _REPORT_STATUSES:
            raise ValueError(f"invalid report status: {self.status}")
        if self.generation_mode != "structured_sections":
            raise ValueError("generation_mode must be structured_sections")
        _validate_digest(self.source_catalog_digest, "source_catalog_digest")
        _validate_digest(self.dataset_registry_digest, "dataset_registry_digest")
        _require_exact_type(self.section_states, dict, "section_states")
        for section_id, section_state in self.section_states.items():
            _require_text(section_id, "section state key", allow_empty=False)
            if not isinstance(section_state, SectionRunState):
                raise TypeError("section_states values must be SectionRunState")
            section_state.validate()
            if section_state.section_id != section_id:
                raise ValueError("section state key does not match section_id")
        _require_text(self.render_status, "render_status", allow_empty=False)
        if self.render_status not in _RENDER_STATUSES:
            raise ValueError(f"invalid render status: {self.render_status}")
        _require_exact_type(self.integrity_validated, bool, "integrity_validated")
        _require_exact_type(self.validation_errors, list, "validation_errors")
        for item in self.validation_errors:
            if type(item) is not dict or set(item) != {"code", "message"}:
                raise ValueError("validation_errors must contain exact code/message summaries")
            _require_text(item["code"], "validation error code", allow_empty=False)
            _require_text(item["message"], "validation error message")
            if len(item["message"]) > 512:
                raise ValueError("validation error message is too long")
        if not isinstance(self.metadata, ReportMetadata):
            raise TypeError("metadata must be ReportMetadata")

    def mark_processing(self) -> None:
        if self.status != "pending":
            raise self._invalid_transition("only a pending report can start processing")
        self.status = "processing"

    def mark_failed(self, error_code: str) -> None:
        _require_text(error_code, "error_code", allow_empty=False)
        if self.status == "completed":
            raise self._invalid_transition("a completed report cannot fail")
        self._progress_floor = self.get_progress()
        self.status = "failed"
        self.render_status = "failed"
        self.integrity_validated = False
        self.error_code = error_code

    def mark_rendering(self) -> None:
        if self.status not in {"processing", "pending"} or self.render_status != "pending":
            raise self._invalid_transition("rendering requires a pending render")
        self.render_status = "rendering"

    def mark_render_validated(self) -> None:
        if self.render_status != "rendering" or self.status in {"failed", "completed"}:
            raise self._invalid_transition("render validation requires an active render")
        self.render_status = "validated"
        self.integrity_validated = True

    def mark_completed(self, report_path: str | os.PathLike[str]) -> None:
        path = Path(report_path)
        required_ok = all(
            not item.required or item.status == "validated"
            for item in self.section_states.values()
        )
        formal_name = (
            bool(path.name) and not path.name.startswith(".")
            and path.suffix.lower() == ".html"
        )
        try:
            nonempty_file = path.is_file() and path.stat().st_size > 0
        except OSError:
            nonempty_file = False
        if (
            self.status in {"failed", "completed"}
            or self.render_status != "validated"
            or not self.integrity_validated
            or not required_ok
            or self.temporary_report_path
            or not formal_name
            or not nonempty_file
        ):
            raise ReportEngineError(
                "HTML_ASSEMBLY_INVALID",
                "report completion preconditions are not satisfied",
            )
        self.final_report_path = str(path.resolve())
        self.status = "completed"

    def get_progress(self) -> float:
        if self.status == "completed":
            return 100.0
        total = len(self.section_states)
        decided = sum(
            item.status in {"not_applicable", "validated", "failed"}
            for item in self.section_states.values()
        )
        progress = 15.0 if self.outline_version else 0.0
        if total:
            progress += decided / total * 70.0
        if self.render_status == "rendering":
            progress += 5.0
        elif self.render_status == "validated":
            progress += 10.0
        return min(95.0, max(progress, self._progress_floor))

    def to_dict(self) -> Dict[str, Any]:
        self._validate()
        return {
            "schema_version": self.schema_version,
            "task_id": self.task_id,
            "query": self.query,
            "status": self.status,
            "progress": self.get_progress(),
            "generation_mode": self.generation_mode,
            "outline_version": self.outline_version,
            "source_catalog_digest": self.source_catalog_digest,
            "dataset_registry_digest": self.dataset_registry_digest,
            "section_states": {
                key: value.to_dict() for key, value in self.section_states.items()
            },
            "render_status": self.render_status,
            "integrity_validated": self.integrity_validated,
            "error_code": self.error_code,
            "validation_errors": deepcopy(self.validation_errors),
            "temporary_report_path": self.temporary_report_path,
            "final_report_path": self.final_report_path,
            "metadata": self.metadata.to_dict(),
        }

    def save_to_file(self, file_path: str | os.PathLike[str]) -> None:
        destination = Path(file_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True
        ).encode("utf-8")
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w+b", dir=destination.parent,
                prefix=f".{destination.name}.", suffix=".tmp", delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, destination)
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass

    @classmethod
    def load_from_file(cls, file_path: str | os.PathLike[str]) -> "ReportState":
        try:
            raw = json.loads(Path(file_path).read_bytes().decode("utf-8"))
            if type(raw) is not dict or set(raw) != cls._SERIALIZED_KEYS:
                raise ValueError("state fields do not match schema v2")
            if raw.get("schema_version") != 2:
                raise ValueError("state schema is unsupported")
            if type(raw["progress"]) not in {int, float} or not math.isfinite(raw["progress"]):
                raise ValueError("state progress is invalid")
            section_raw = raw["section_states"]
            if type(section_raw) is not dict:
                raise TypeError("section_states must be an object")
            sections: Dict[str, SectionRunState] = {}
            expected_section_keys = set(SectionRunState.__dataclass_fields__)
            for key, value in section_raw.items():
                if type(value) is not dict or set(value) != expected_section_keys:
                    raise ValueError("section state fields do not match schema v2")
                section = SectionRunState(**value)
                if section.section_id != key:
                    raise ValueError("section state key does not match section_id")
                sections[key] = section
            metadata_raw = raw["metadata"]
            if type(metadata_raw) is not dict or set(metadata_raw) != {
                "query", "template_used", "generation_time", "timestamp"
            }:
                raise ValueError("metadata fields do not match schema v2")
            state = cls(
                schema_version=raw["schema_version"], task_id=raw["task_id"],
                query=raw["query"], status=raw["status"],
                generation_mode=raw["generation_mode"],
                outline_version=raw["outline_version"],
                source_catalog_digest=raw["source_catalog_digest"],
                dataset_registry_digest=raw["dataset_registry_digest"],
                section_states=sections, render_status=raw["render_status"],
                integrity_validated=raw["integrity_validated"],
                error_code=raw["error_code"],
                validation_errors=raw["validation_errors"],
                temporary_report_path=raw["temporary_report_path"],
                final_report_path=raw["final_report_path"],
                metadata=ReportMetadata(**metadata_raw),
            )
            persisted_progress = float(raw["progress"])
            computed = state.get_progress()
            if state.status != "failed" and persisted_progress != computed:
                raise ValueError("state progress does not match state fields")
            state._progress_floor = persisted_progress if state.status == "failed" else 0.0
            state.html_content = ""
            return state
        except ReportEngineError:
            raise
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise ReportEngineError(
                "STATE_RERUN_REQUIRED",
                "report state is unsupported or invalid; rerun the report",
            ) from exc
