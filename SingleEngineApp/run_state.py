"""Run-scoped persistence and recovery contracts for Streamlit engine pages."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, MutableMapping, Optional


SCHEMA_VERSION = 1
ALLOWED_ENGINES = frozenset({"query", "media", "insight", "report"})
ALLOWED_STATUSES = frozenset({"running", "completed", "failed"})
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
MANIFEST_KEYS = frozenset(
    {
        "schema_version",
        "run_id",
        "engine",
        "query",
        "status",
        "completed_paragraphs",
        "total_paragraphs",
        "report_path",
        "state_path",
        "content_digest",
        "error_code",
        "error_message",
        "created_at",
        "updated_at",
    }
)
_LOCK_RETRY_SECONDS = 0.01
_LOCK_TIMEOUT_SECONDS = 5.0
_LOCK_STALE_SECONDS = 30.0


class RunStateError(RuntimeError):
    """A stable page-state error safe to show without report contents."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _now() -> str:
    return datetime.now().astimezone().isoformat()


def _validate_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or RUN_ID_PATTERN.fullmatch(run_id) is None:
        raise RunStateError("RUN_MANIFEST_INVALID", "run_id 格式无效")
    return run_id


def _validate_engine(engine: str) -> str:
    if engine not in ALLOWED_ENGINES:
        raise RunStateError("RUN_MANIFEST_INVALID", "Engine 名称无效")
    return engine


@dataclass(frozen=True)
class RunManifest:
    schema_version: int
    run_id: str
    engine: str
    query: str
    status: str
    completed_paragraphs: int
    total_paragraphs: int
    report_path: str
    state_path: str
    content_digest: str
    error_code: str
    error_message: str
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单版本不受支持")
        _validate_run_id(self.run_id)
        _validate_engine(self.engine)
        if not isinstance(self.query, str) or not self.query.strip():
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单查询为空")
        if self.status not in ALLOWED_STATUSES:
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单状态无效")
        if type(self.completed_paragraphs) is not int or type(self.total_paragraphs) is not int:
            raise RunStateError("RUN_MANIFEST_INVALID", "段落计数必须是整数")
        if self.completed_paragraphs < 0 or self.total_paragraphs < 0:
            raise RunStateError("RUN_MANIFEST_INVALID", "段落计数不能为负数")
        if self.total_paragraphs and self.completed_paragraphs > self.total_paragraphs:
            raise RunStateError("RUN_MANIFEST_INVALID", "已完成段落数超过总数")
        for name in (
            "report_path",
            "state_path",
            "content_digest",
            "error_code",
            "error_message",
            "created_at",
            "updated_at",
        ):
            if not isinstance(getattr(self, name), str):
                raise RunStateError("RUN_MANIFEST_INVALID", f"运行清单字段 {name} 类型无效")
        if self.status == "completed":
            if not self.report_path or not self.state_path:
                raise RunStateError("RUN_MANIFEST_INVALID", "完成任务缺少绑定文件")
            if re.fullmatch(r"[0-9a-f]{64}", self.content_digest) is None:
                raise RunStateError("RUN_MANIFEST_INVALID", "完成任务摘要无效")
        if self.status == "failed" and not self.error_code:
            raise RunStateError("RUN_MANIFEST_INVALID", "失败任务缺少错误码")

    @classmethod
    def running(
        cls,
        run_id: str,
        engine: str,
        query: str,
        *,
        total_paragraphs: int = 0,
    ) -> "RunManifest":
        timestamp = _now()
        return cls(
            schema_version=SCHEMA_VERSION,
            run_id=run_id,
            engine=engine,
            query=query,
            status="running",
            completed_paragraphs=0,
            total_paragraphs=total_paragraphs,
            report_path="",
            state_path="",
            content_digest="",
            error_code="",
            error_message="",
            created_at=timestamp,
            updated_at=timestamp,
        )

    def completed(
        self,
        *,
        report_path: str,
        state_path: str,
        content_digest: str,
        completed_paragraphs: Optional[int] = None,
        total_paragraphs: Optional[int] = None,
    ) -> "RunManifest":
        completed = self.completed_paragraphs if completed_paragraphs is None else completed_paragraphs
        total = self.total_paragraphs if total_paragraphs is None else total_paragraphs
        return replace(
            self,
            status="completed",
            completed_paragraphs=completed,
            total_paragraphs=total,
            report_path=report_path,
            state_path=state_path,
            content_digest=content_digest,
            error_code="",
            error_message="",
            updated_at=_now(),
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RunManifest":
        if not isinstance(payload, Mapping) or set(payload) != MANIFEST_KEYS:
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单字段不符合 schema")
        try:
            return cls(**dict(payload))
        except TypeError as exc:
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单字段类型无效") from exc

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RestoredRun:
    manifest: RunManifest
    report_content: str
    state: Any


class RunManifestStore:
    """Own per-engine run manifests and validate exact completed artifacts."""

    def __init__(self, project_root: Path | str, runs_dir: Path | str = ".bettafish/runs") -> None:
        self.project_root = Path(project_root).resolve()
        runs_path = Path(runs_dir)
        self.runs_root = (
            runs_path.resolve() if runs_path.is_absolute() else (self.project_root / runs_path).resolve()
        )
        if not _is_within(self.runs_root, self.project_root):
            raise RunStateError("RUN_MANIFEST_INVALID", "运行目录越界")

    def manifest_path(self, run_id: str, engine: str) -> Path:
        _validate_run_id(run_id)
        _validate_engine(engine)
        return self.runs_root / run_id / f"{engine}.json"

    def load(self, run_id: str, engine: str) -> Optional[RunManifest]:
        path = self.manifest_path(run_id, engine)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单无法读取") from exc
        manifest = RunManifest.from_dict(payload)
        if manifest.run_id != run_id or manifest.engine != engine:
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单身份不一致")
        return manifest

    def write(self, manifest: RunManifest) -> Path:
        with self._manifest_lock(manifest.run_id, manifest.engine):
            return self._write_unlocked(manifest)

    def _write_unlocked(self, manifest: RunManifest) -> Path:
        path = self.manifest_path(manifest.run_id, manifest.engine)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            manifest.to_dict(), ensure_ascii=False, sort_keys=True, indent=2
        ).encode("utf-8")
        temporary: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            return path
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def create_running(
        self,
        run_id: str,
        engine: str,
        query: str,
        *,
        total_paragraphs: int = 0,
    ) -> RunManifest:
        with self._manifest_lock(run_id, engine):
            if self.load(run_id, engine) is not None:
                raise RunStateError(
                    "RUN_MANIFEST_INVALID", "运行清单已存在，不能重复创建"
                )
            manifest = RunManifest.running(
                run_id, engine, query, total_paragraphs=total_paragraphs
            )
            self._write_unlocked(manifest)
            return manifest

    def mark_completed(
        self,
        run_id: str,
        engine: str,
        *,
        query: str,
        report_path: Path | str,
        state_path: Path | str,
        completed_paragraphs: int = 0,
        total_paragraphs: int = 0,
    ) -> RunManifest:
        with self._manifest_lock(run_id, engine):
            current = self.load(run_id, engine)
            if current is None or current.status != "running" or current.query != query:
                raise RunStateError("RUN_MANIFEST_INVALID", "运行清单不能转换为完成状态")
            report = self._project_file(report_path, "RUN_REPORT_MISSING")
            state = self._project_file(state_path, "RUN_STATE_INVALID")
            digest = hashlib.sha256(report.read_bytes()).hexdigest()
            manifest = current.completed(
                report_path=report.relative_to(self.project_root).as_posix(),
                state_path=state.relative_to(self.project_root).as_posix(),
                content_digest=digest,
                completed_paragraphs=completed_paragraphs,
                total_paragraphs=total_paragraphs,
            )
            self._write_unlocked(manifest)
            return manifest

    def mark_failed(
        self,
        run_id: str,
        engine: str,
        *,
        query: str,
        error_code: str,
        error_message: str,
    ) -> RunManifest:
        with self._manifest_lock(run_id, engine):
            current = self.load(run_id, engine)
            if current is None:
                current = RunManifest.running(run_id, engine, query)
            if current.query != query:
                raise RunStateError("RUN_MANIFEST_INVALID", "运行清单查询不一致")
            if current.status != "running":
                raise RunStateError("RUN_MANIFEST_INVALID", "终态运行清单不能再次转换")
            manifest = replace(
                current,
                status="failed",
                error_code=str(error_code or "RUN_FAILED"),
                error_message=str(error_message or "运行失败"),
                updated_at=_now(),
            )
            self._write_unlocked(manifest)
            return manifest

    @contextmanager
    def _manifest_lock(self, run_id: str, engine: str):
        lock_path = self.manifest_path(run_id, engine).with_suffix(".json.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        token = f"{os.getpid()}:{uuid.uuid4().hex}"
        payload = json.dumps(
            {"pid": os.getpid(), "token": token, "created_ns": time.time_ns()},
            sort_keys=True,
        ).encode("ascii")
        deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        while True:
            try:
                descriptor = os.open(str(lock_path), flags, 0o600)
            except FileExistsError:
                self._remove_stale_lock(lock_path)
                if time.monotonic() >= deadline:
                    raise RunStateError(
                        "RUN_MANIFEST_INVALID", "运行清单正在被其他进程更新"
                    )
                time.sleep(_LOCK_RETRY_SECONDS)
                continue
            try:
                os.write(descriptor, payload)
                os.fsync(descriptor)
            except Exception:
                os.close(descriptor)
                try:
                    lock_path.unlink()
                except FileNotFoundError:
                    pass
                raise
            else:
                os.close(descriptor)
                break
        try:
            yield
        finally:
            self._release_manifest_lock(lock_path, token)

    def _remove_stale_lock(self, lock_path: Path) -> None:
        try:
            stat = lock_path.stat()
        except FileNotFoundError:
            return
        age = max(0.0, time.time() - stat.st_mtime)
        if age < _LOCK_STALE_SECONDS:
            return
        try:
            owner = json.loads(lock_path.read_text(encoding="ascii"))
            pid = int(owner.get("pid", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pid = 0
        if pid and _process_is_alive(pid):
            return
        try:
            current = lock_path.stat()
            if current.st_mtime_ns == stat.st_mtime_ns and current.st_size == stat.st_size:
                lock_path.unlink()
        except FileNotFoundError:
            pass

    def _release_manifest_lock(self, lock_path: Path, token: str) -> None:
        try:
            owner = json.loads(lock_path.read_text(encoding="ascii"))
            if owner.get("token") == token:
                lock_path.unlink()
        except (FileNotFoundError, OSError, json.JSONDecodeError, AttributeError):
            pass

    def restore_completed(
        self,
        run_id: str,
        engine: str,
        *,
        query: str,
        output_dir: Path | str,
        state_loader: Callable[[str], Any],
    ) -> RestoredRun:
        manifest = self.load(run_id, engine)
        if manifest is None:
            raise RunStateError("RUN_MANIFEST_NOT_FOUND", "没有找到该任务的运行清单")
        if manifest.query != query:
            raise RunStateError("RUN_MANIFEST_INVALID", "运行清单查询不一致")
        if manifest.status == "running":
            raise RunStateError("RUN_INCOMPLETE", "任务尚未完成，需要显式重试")
        if manifest.status == "failed":
            raise RunStateError(manifest.error_code, manifest.error_message or "任务失败")

        allowed_dir = self._resolve_project_path(output_dir)
        report = self._bound_artifact(manifest.report_path, allowed_dir, "RUN_REPORT_MISSING")
        state_path = self._bound_artifact(manifest.state_path, allowed_dir, "RUN_STATE_INVALID")
        report_bytes = report.read_bytes()
        if hashlib.sha256(report_bytes).hexdigest() != manifest.content_digest:
            raise RunStateError("RUN_REPORT_DIGEST_MISMATCH", "报告摘要校验失败")
        try:
            content = report_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RunStateError("RUN_STATE_INVALID", "报告不是有效 UTF-8") from exc
        if not content.strip():
            raise RunStateError("RUN_STATE_INVALID", "报告内容为空")
        try:
            state = state_loader(str(state_path))
        except Exception as exc:
            raise RunStateError("RUN_STATE_INVALID", "Engine State 无法读取") from exc
        if getattr(state, "query", None) != query:
            raise RunStateError("RUN_STATE_INVALID", "Engine State 查询不一致")
        if getattr(state, "is_completed", None) is not True:
            raise RunStateError("RUN_STATE_INVALID", "Engine State 未完成")
        if getattr(state, "final_report", None) != content:
            raise RunStateError("RUN_STATE_INVALID", "Engine State 与报告内容不一致")
        return RestoredRun(manifest=manifest, report_content=content, state=state)

    def _resolve_project_path(self, path: Path | str) -> Path:
        candidate = Path(path)
        return candidate.resolve() if candidate.is_absolute() else (self.project_root / candidate).resolve()

    def _project_file(self, path: Path | str, error_code: str) -> Path:
        candidate = self._resolve_project_path(path)
        if not _is_within(candidate, self.project_root) or not candidate.is_file():
            raise RunStateError(error_code, "任务文件不存在或越界")
        return candidate

    def _bound_artifact(self, path: str, output_dir: Path, error_code: str) -> Path:
        if not isinstance(path, str) or not path or Path(path).is_absolute():
            raise RunStateError("RUN_MANIFEST_INVALID", "清单文件路径无效")
        candidate = (self.project_root / path).resolve()
        if not _is_within(candidate, output_dir):
            raise RunStateError("RUN_MANIFEST_INVALID", "清单文件路径越界")
        if not candidate.is_file():
            raise RunStateError(error_code, "清单绑定文件不存在")
        return candidate


def _is_within(candidate: Path, parent: Path) -> bool:
    try:
        candidate.relative_to(parent)
    except ValueError:
        return False
    return True


def _process_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def execution_key(engine: str, run_id: str) -> str:
    return f"auto_search_executed:{_validate_engine(engine)}:{_validate_run_id(run_id)}"


def view_key(engine: str, run_id: str) -> str:
    return f"engine_run_view:{_validate_engine(engine)}:{_validate_run_id(run_id)}"


def decide_run_action(
    session: MutableMapping[str, Any],
    manifest: Optional[RunManifest],
    engine: str,
    run_id: str,
    query: str,
    auto_search: bool,
) -> str:
    key = view_key(engine, run_id)
    view = session.get(key)
    if isinstance(view, Mapping) and view.get("status") == "completed":
        return "display"
    if manifest is not None and manifest.status == "completed":
        return "recover"
    if execution_key(engine, run_id) in session:
        return "status"
    if manifest is not None and manifest.status in {"running", "failed"}:
        return "status"
    return "start" if auto_search and bool(str(query).strip()) else "wait"
