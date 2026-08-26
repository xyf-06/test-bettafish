"""Run-scoped dependency coordination for final report generation."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Tuple

from SingleEngineApp.run_state import RunManifest, RunManifestStore, RunStateError


DEPENDENCY_ENGINES = ("query", "media", "insight")
DEFAULT_OUTPUT_DIRS = {
    engine: f"{engine}_engine_streamlit_reports"
    for engine in DEPENDENCY_ENGINES
}


@dataclass(frozen=True)
class DependencyInspection:
    status: str
    ready: bool
    pending_engines: Tuple[str, ...] = ()
    failed_engines: Tuple[str, ...] = ()
    error_code: str = ""
    error_message: str = ""
    manifests: Mapping[str, RunManifest] = field(default_factory=dict)
    report_paths: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "ready": self.ready,
            "pending_engines": list(self.pending_engines),
            "failed_engines": list(self.failed_engines),
            "error_code": self.error_code,
            "error_message": self.error_message,
        }


@dataclass(frozen=True)
class ReportInputBundle:
    reports: list[str]
    report_paths: Tuple[str, ...]
    forum_logs: str = ""


class ReportRunCoordinator:
    """Validate and load only exact artifacts bound to one analysis run."""

    def __init__(
        self,
        project_root: Path | str,
        *,
        output_dirs: Optional[Mapping[str, Path | str]] = None,
        store: Optional[RunManifestStore] = None,
        readiness_timeout_seconds: float = 7200.0,
        now_provider: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.store = store or RunManifestStore(self.project_root)
        self.readiness_timeout_seconds = max(0.0, float(readiness_timeout_seconds))
        self.now_provider = now_provider or (lambda: datetime.now().astimezone())
        configured = dict(DEFAULT_OUTPUT_DIRS)
        configured.update(dict(output_dirs or {}))
        self.output_dirs = {
            engine: self._resolve_project_path(configured[engine])
            for engine in DEPENDENCY_ENGINES
        }

    def inspect_dependencies(self, run_id: str, query: str) -> DependencyInspection:
        manifests: Dict[str, RunManifest] = {}
        report_paths: Dict[str, str] = {}
        pending = []
        failed = []
        failure_code = ""
        failure_message = ""

        for engine in DEPENDENCY_ENGINES:
            try:
                manifest = self.store.load(run_id, engine)
            except RunStateError as exc:
                failed.append(engine)
                failure_code = failure_code or exc.code
                failure_message = failure_message or str(exc)
                continue
            if manifest is None:
                pending.append(engine)
                continue
            manifests[engine] = manifest
            if manifest.query != query:
                failed.append(engine)
                failure_code = failure_code or "REPORT_QUERY_MISMATCH"
                failure_message = failure_message or "依赖任务查询与当前任务不一致"
                continue
            if manifest.status == "running":
                pending.append(engine)
                continue
            if manifest.status == "failed":
                failed.append(engine)
                failure_code = failure_code or "REPORT_DEPENDENCY_FAILED"
                failure_message = failure_message or "必需分析 Engine 执行失败"
                continue
            try:
                report = self._validate_completed_artifacts(engine, manifest)
            except RunStateError as exc:
                failed.append(engine)
                failure_code = failure_code or exc.code
                failure_message = failure_message or str(exc)
                continue
            report_paths[engine] = str(report)

        if failed:
            if failure_code == "REPORT_DEPENDENCY_FAILED":
                code = failure_code
            else:
                code = failure_code or "REPORT_DEPENDENCY_FAILED"
            return DependencyInspection(
                status="dependency_failed",
                ready=False,
                pending_engines=tuple(pending),
                failed_engines=tuple(failed),
                error_code=code,
                error_message=failure_message,
                manifests=manifests,
                report_paths=report_paths,
            )
        if pending:
            if self._waiting_timed_out(manifests):
                return DependencyInspection(
                    status="dependency_timeout",
                    ready=False,
                    pending_engines=tuple(pending),
                    error_code="REPORT_DEPENDENCY_TIMEOUT",
                    error_message="等待必需分析 Engine 完成超时",
                    manifests=manifests,
                    report_paths=report_paths,
                )
            return DependencyInspection(
                status="waiting",
                ready=False,
                pending_engines=tuple(pending),
                manifests=manifests,
                report_paths=report_paths,
            )
        return DependencyInspection(
            status="ready",
            ready=True,
            manifests=manifests,
            report_paths=report_paths,
        )

    def load_inputs(self, run_id: str, query: str) -> ReportInputBundle:
        inspection = self.inspect_dependencies(run_id, query)
        if not inspection.ready:
            raise RunStateError(
                inspection.error_code or "RUN_INCOMPLETE",
                inspection.error_message or "当前任务的依赖报告尚未完成",
            )
        paths = tuple(inspection.report_paths[engine] for engine in DEPENDENCY_ENGINES)
        reports = []
        for path in paths:
            try:
                content = Path(path).read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise RunStateError("RUN_REPORT_MISSING", "依赖报告无法读取") from exc
            if not content.strip():
                raise RunStateError("RUN_STATE_INVALID", "依赖报告内容为空")
            reports.append(content)
        return ReportInputBundle(
            reports=reports,
            report_paths=paths,
            forum_logs="",
        )

    def _waiting_timed_out(self, manifests: Mapping[str, RunManifest]) -> bool:
        if self.readiness_timeout_seconds <= 0 or not manifests:
            return False
        timestamps = []
        for manifest in manifests.values():
            try:
                timestamps.append(datetime.fromisoformat(manifest.created_at))
            except ValueError:
                raise RunStateError("RUN_MANIFEST_INVALID", "依赖任务时间戳无效")
        started_at = min(timestamps)
        now = self.now_provider()
        if started_at.tzinfo is not None and now.tzinfo is None:
            now = now.astimezone()
        elif started_at.tzinfo is None and now.tzinfo is not None:
            started_at = started_at.replace(tzinfo=now.tzinfo)
        return (now - started_at).total_seconds() > self.readiness_timeout_seconds

    def _validate_completed_artifacts(
        self,
        engine: str,
        manifest: RunManifest,
    ) -> Path:
        report = self._bound_file(
            manifest.report_path,
            self.output_dirs[engine],
            "RUN_REPORT_MISSING",
        )
        self._bound_file(
            manifest.state_path,
            self.output_dirs[engine],
            "RUN_STATE_INVALID",
        )
        try:
            digest = hashlib.sha256(report.read_bytes()).hexdigest()
        except OSError as exc:
            raise RunStateError("RUN_REPORT_MISSING", "依赖报告无法读取") from exc
        if digest != manifest.content_digest:
            raise RunStateError("RUN_REPORT_DIGEST_MISMATCH", "依赖报告摘要不匹配")
        return report

    def _bound_file(self, value: str, allowed_dir: Path, error_code: str) -> Path:
        if not isinstance(value, str) or not value or Path(value).is_absolute():
            raise RunStateError("RUN_MANIFEST_INVALID", "依赖文件路径无效")
        candidate = self._resolve_project_path(value)
        if not self._is_within(candidate, allowed_dir):
            raise RunStateError("RUN_MANIFEST_INVALID", "依赖文件路径越界")
        if not candidate.is_file():
            raise RunStateError(error_code, "依赖文件不存在")
        return candidate

    def _resolve_project_path(self, value: Path | str) -> Path:
        candidate = Path(value)
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (self.project_root / candidate).resolve()
        )
        if not self._is_within(resolved, self.project_root):
            raise RunStateError("RUN_MANIFEST_INVALID", "路径越出项目目录")
        return resolved

    @staticmethod
    def _is_within(candidate: Path, parent: Path) -> bool:
        try:
            candidate.relative_to(parent)
            return True
        except ValueError:
            return False
