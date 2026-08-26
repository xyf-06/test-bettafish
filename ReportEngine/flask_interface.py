"""
Report Engine Flask接口
提供HTTP API用于报告生成
"""

import os
import hashlib
import inspect
import re
import threading
from datetime import datetime
from pathlib import Path
from flask import Blueprint, request, jsonify, Response, send_file
from typing import Dict, Any
from loguru import logger
from .agent import ReportAgent, create_agent, publication_run_token
from .errors import ReportEngineError
from .run_manifest import ReportInputBundle, ReportRunCoordinator
from .state import ReportState
from .utils.config import settings
from SingleEngineApp.run_state import RunManifest, RunManifestStore, RunStateError


# 创建Blueprint
report_bp = Blueprint('report_engine', __name__)

# 全局变量
report_agent = None
current_task = None
generation_in_progress = False
task_lock = threading.Lock()
PROJECT_ROOT = Path(__file__).resolve().parents[1]
manifest_store = RunManifestStore(PROJECT_ROOT)
report_coordinator = ReportRunCoordinator(
    PROJECT_ROOT,
    store=manifest_store,
    readiness_timeout_seconds=settings.REPORT_ENGINE_READINESS_TIMEOUT_SECONDS,
)

_MAX_LOG_LINES = 200
_MAX_LOG_BYTES = 256 * 1024
_LOG_LINE_PATTERN = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}"
    r"(?:[.,]\d{1,6})?(?:[+-]\d{2}:\d{2})?)\s*\|\s*"
    r"(?P<level>[A-Z]+)\s*\|.*?-\s*(?P<message>.*)$"
)
_LOG_LEVELS = frozenset(("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"))
_LOG_ERROR_LEVELS = frozenset(("ERROR", "CRITICAL"))
_EXPLICIT_ERROR_CODE_PATTERN = re.compile(
    r"\b(?:code|error_code)=(?P<code>[A-Z][A-Z0-9_]{2,63})\b"
)
_REPORT_LOG_MESSAGES = {
    "REPORT_LOG_EVENT": "报告日志事件",
    "REPORT_LOG_ERROR": "报告处理发生错误",
    "RUNTIME_FAILURE": "报告服务运行失败",
    "LLM_OUTPUT_TRUNCATED": "模型输出长度受限",
    "LLM_STREAM_INCOMPLETE": "模型响应传输未完成",
    "SECTION_SCHEMA_INVALID": "报告章节格式无效",
    "SECTION_SOURCE_UNSUPPORTED": "报告章节引用无效",
    "REQUIRED_SECTION_FAILED": "必要报告章节生成失败",
    "CHART_DATA_UNVERIFIED": "图表数据未通过验证",
    "HTML_ASSEMBLY_INVALID": "报告页面验证失败",
    "ASSET_RENDER_FAILED": "报告资源渲染失败",
    "REPORT_NOT_READY": "报告结果尚未准备完成",
    "REPORT_CANCELLED": "报告任务已取消",
    "REPORT_ENGINE_BUSY": "报告服务正在处理其他任务",
}


def _safe_log_entry(line: str, sequence: int) -> Dict[str, Any]:
    match = _LOG_LINE_PATTERN.match(line)
    if match:
        timestamp = match.group("timestamp")
        candidate_level = match.group("level")
        level = candidate_level if candidate_level in _LOG_LEVELS else "INFO"
        code_match = _EXPLICIT_ERROR_CODE_PATTERN.search(match.group("message"))
    else:
        timestamp = ""
        level = "INFO"
        code_match = None
    if code_match and code_match.group("code") in _REPORT_LOG_MESSAGES:
        event_code = code_match.group("code")
    elif level in _LOG_ERROR_LEVELS:
        event_code = "REPORT_LOG_ERROR"
    else:
        event_code = "REPORT_LOG_EVENT"
    return {
        "sequence": sequence,
        "timestamp": timestamp,
        "level": level,
        "event_code": event_code,
        "message": _REPORT_LOG_MESSAGES[event_code],
    }


def _report_log_payload(raw_log: bytes, log_cursor: str = "") -> Dict[str, Any]:
    numbered_lines = [
        (sequence, line)
        for sequence, line in enumerate(
            raw_log.decode("utf-8", errors="replace").splitlines(), start=1
        )
        if line.strip()
    ]
    return {
        "success": True,
        "log_cursor": log_cursor or hashlib.sha256(raw_log).hexdigest(),
        "log_lines": [
            _safe_log_entry(line, sequence)
            for sequence, line in numbered_lines[-_MAX_LOG_LINES:]
        ],
    }


def _read_report_log_tail(log_file: str | os.PathLike[str]) -> tuple[bytes, str]:
    path = Path(log_file)
    try:
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            offset = max(0, stat.st_size - _MAX_LOG_BYTES)
            stream.seek(offset)
            raw_log = stream.read(_MAX_LOG_BYTES)
    except FileNotFoundError:
        raw_log = b""
        identity = b"missing"
    else:
        if offset:
            newline = raw_log.find(b"\n")
            raw_log = raw_log[newline + 1:] if newline >= 0 else b""
        identity = (
            f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"
        ).encode("ascii", errors="replace")
    bounded_digest = hashlib.sha256(raw_log).digest()
    cursor = hashlib.sha256(identity + b"\0" + bounded_digest).hexdigest()
    return raw_log, cursor


def initialize_report_engine():
    """初始化Report Engine"""
    global report_agent
    try:
        report_agent = create_agent()
        logger.info("Report Engine初始化成功")
        return True
    except Exception as e:
        logger.exception(f"Report Engine初始化失败: {str(e)}")
        return False


class ReportTask:
    """报告生成任务"""

    def __init__(self, query: str, run_id: str, custom_template: str = ""):
        self.task_id = run_id
        self.run_id = run_id
        self.query = query
        self.custom_template = custom_template
        self.status = "pending"  # pending, running, completed, error
        self.progress = 0
        self.result = None
        self.error_message = ""
        self.error_code = ""
        self.created_at = datetime.now()
        self.updated_at = datetime.now()
        self.html_content = ""
        self.report_file_path = ""
        self.report_file_relative_path = ""
        self.report_file_name = ""
        self.state_file_path = ""
        self.state_file_relative_path = ""
        self.current_section_id = ""
        self.applicable_section_count = 0
        self.validated_section_count = 0
        self.omitted_section_count = 0
        self.report_validated = False
        self.manifest_path = ""

    @property
    def report_file_ready(self) -> bool:
        if not (
            self.status == "completed"
            and self.report_validated
            and self.report_file_path
        ):
            return False
        path = Path(self.report_file_path)
        return not path.name.startswith(".") and path.suffix.lower() == ".html"

    def update_status(
        self,
        status: str,
        progress: int = None,
        error_message: str = "",
        error_code: str = "",
    ):
        """更新任务状态"""
        self.status = status
        if progress is not None:
            self.progress = progress
        self.error_message = error_message
        self.error_code = error_code
        self.updated_at = datetime.now()

    def update_section_progress(self, event: Dict[str, Any]) -> None:
        section_id = event.get("section_id", self.current_section_id)
        if isinstance(section_id, str):
            self.current_section_id = section_id[:64]
        for name in (
            "applicable_section_count",
            "validated_section_count",
            "omitted_section_count",
        ):
            value = event.get(name, getattr(self, name))
            if type(value) is int and value >= 0:
                setattr(self, name, value)
        if self.applicable_section_count:
            self.progress = min(
                85,
                30
                + int(
                    55
                    * min(
                        self.validated_section_count,
                        self.applicable_section_count,
                    )
                    / self.applicable_section_count
                ),
            )
        self.updated_at = datetime.now()

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            'task_id': self.task_id,
            'run_id': self.run_id,
            'query': self.query,
            'status': self.status,
            'progress': self.progress,
            'error_message': self.error_message,
            'error_code': self.error_code,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
            'has_result': bool(
                self.status == "completed"
                and self.report_validated
                and self.html_content
            ),
            'report_file_ready': self.report_file_ready,
            'report_file_name': self.report_file_name,
            'report_file_path': (
                self.report_file_relative_path if self.report_file_ready else ""
            ),
            'current_section_id': self.current_section_id,
            'applicable_section_count': self.applicable_section_count,
            'validated_section_count': self.validated_section_count,
            'omitted_section_count': self.omitted_section_count,
            'report_validated': self.report_validated,
            'manifest_path': self.manifest_path,
        }


def _manifest_task(manifest: RunManifest) -> Dict[str, Any]:
    manifest_status = {
        "running": "running",
        "completed": "completed",
        "failed": "error",
    }[manifest.status]
    artifact_ready = False
    if manifest.status == "completed":
        try:
            _load_completed_report(manifest.run_id)
            artifact_ready = True
        except RunStateError:
            artifact_ready = False
    binding_failed = manifest.status == "completed" and not artifact_ready
    status = "error" if binding_failed else manifest_status
    report_path = manifest.report_path if artifact_ready else ""
    return {
        "task_id": manifest.run_id,
        "run_id": manifest.run_id,
        "query": manifest.query,
        "status": status,
        "progress": 100 if status == "completed" else 0 if status == "error" else 10,
        "error_message": (
            "报告尚未通过发布校验" if binding_failed else manifest.error_message
        ),
        "error_code": "REPORT_NOT_READY" if binding_failed else manifest.error_code,
        "created_at": manifest.created_at,
        "updated_at": manifest.updated_at,
        "has_result": artifact_ready,
        "report_file_ready": artifact_ready,
        "report_file_name": Path(report_path).name if report_path else "",
        "report_file_path": report_path,
        "current_section_id": "",
        "applicable_section_count": manifest.total_paragraphs,
        "validated_section_count": manifest.completed_paragraphs,
        "omitted_section_count": 0,
        "report_validated": artifact_ready,
        "manifest_path": "",
    }


def _task_for_run(run_id: str) -> Dict[str, Any] | None:
    if current_task and current_task.run_id == run_id:
        return current_task.to_dict()
    manifest = manifest_store.load(run_id, "report")
    return _manifest_task(manifest) if manifest else None


def _load_completed_report(run_id: str) -> tuple[RunManifest, Path, str]:
    manifest = manifest_store.load(run_id, "report")
    if manifest is None:
        raise RunStateError("RUN_MANIFEST_NOT_FOUND", "没有找到最终报告任务")
    if manifest.status != "completed":
        raise RunStateError("RUN_INCOMPLETE", "最终报告尚未完成")
    project_root = report_coordinator.project_root
    allowed_dir = (project_root / settings.OUTPUT_DIR).resolve()

    def bound_file(value: str, code: str, suffix: str) -> Path:
        relative = Path(value)
        if relative.is_absolute() or relative.name.startswith("."):
            raise RunStateError("RUN_MANIFEST_INVALID", "最终报告路径无效")
        candidate = (project_root / relative).resolve()
        try:
            candidate.relative_to(allowed_dir)
        except ValueError as exc:
            raise RunStateError("RUN_MANIFEST_INVALID", "最终报告路径越界") from exc
        if not _is_formal_artifact(candidate, suffix) or not candidate.is_file():
            raise RunStateError(code, "最终报告绑定文件不存在")
        return candidate

    report_path = bound_file(manifest.report_path, "RUN_REPORT_MISSING", ".html")
    state_path = bound_file(manifest.state_path, "RUN_STATE_INVALID", ".json")
    content = report_path.read_bytes()
    if hashlib.sha256(content).hexdigest() != manifest.content_digest:
        raise RunStateError("RUN_REPORT_DIGEST_MISMATCH", "最终报告摘要不匹配")
    try:
        html = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RunStateError("RUN_STATE_INVALID", "最终报告不是有效 UTF-8") from exc
    _validate_completed_state(
        state_path, report_path, manifest.run_id, manifest.query
    )
    return manifest, report_path, html


def _validate_completed_state(
    state_path: Path,
    report_path: Path,
    task_id: str,
    query: str,
) -> ReportState:
    try:
        state = ReportState.load_from_file(state_path)
        state_report_path = Path(state.final_report_path)
        required_validated = all(
            not section.required or section.status == "validated"
            for section in state.section_states.values()
        )
        valid = (
            state.schema_version == 2
            and state.task_id == task_id
            and state.query == query
            and state.status == "completed"
            and state.render_status == "validated"
            and state.integrity_validated is True
            and not state.temporary_report_path
            and bool(state.final_report_path)
            and state_report_path.resolve() == report_path.resolve()
            and required_validated
        )
    except Exception as exc:
        raise RunStateError(
            "RUN_STATE_INVALID", "最终报告状态无法验证"
        ) from exc
    if not valid:
        raise RunStateError("RUN_STATE_INVALID", "最终报告状态绑定无效")
    return state


def _safe_manifest_path(run_id: str) -> str:
    try:
        path = manifest_store.manifest_path(run_id, "report").resolve()
        return path.relative_to(report_coordinator.project_root).as_posix()
    except (AttributeError, ValueError, RunStateError):
        return ""


def _report_not_ready():
    return jsonify(
        {
            "success": False,
            "error_code": "REPORT_NOT_READY",
            "error": "报告尚未通过发布校验",
        }
    ), 400


def _runtime_failure_response(message: str = "报告服务处理失败"):
    return jsonify(
        {
            "success": False,
            "error_code": "RUNTIME_FAILURE",
            "error": message,
        }
    ), 500


def _mark_report_manifest_failed(task: ReportTask, query: str, code: str) -> None:
    try:
        existing = manifest_store.load(task.run_id, "report")
        if existing is not None and existing.status == "running":
            manifest_store.mark_failed(
                task.run_id,
                "report",
                query=query,
                error_code=code,
                error_message="最终报告生成失败",
            )
    except RunStateError:
        logger.exception("Failed to persist report failure manifest")


def _agent_generate_kwargs(
    task: ReportTask,
    query: str,
    input_bundle: ReportInputBundle,
    custom_template: str,
    progress_callback,
) -> Dict[str, Any]:
    kwargs = {
        "query": query,
        "reports": input_bundle.reports,
        "forum_logs": input_bundle.forum_logs,
        "custom_template": custom_template,
        "save_report": True,
        "task_id": task.run_id,
    }
    try:
        parameters = inspect.signature(report_agent.generate_report).parameters
    except (TypeError, ValueError):
        parameters = {}
    if "progress_callback" in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    ):
        kwargs["progress_callback"] = progress_callback
    return kwargs


def _agent_publication_validated(
    result: Dict[str, Any], task: ReportTask, query: str
) -> bool:
    required = {
        "html_content",
        "report_filename",
        "report_filepath",
        "report_relative_path",
        "state_filepath",
        "state_relative_path",
    }
    if type(result) is not dict or not required <= set(result):
        return False
    report_path = _formal_output_artifact(result["report_filepath"], ".html")
    state_path = _formal_output_artifact(result["state_filepath"], ".json")
    if (
        not result["html_content"]
        or report_path is None
        or state_path is None
        or not report_path.is_file()
        or not state_path.is_file()
    ):
        return False
    try:
        persisted_state = _validate_completed_state(
            state_path,
            report_path,
            task.run_id,
            query,
        )
    except (AttributeError, RunStateError):
        return False
    agent_state = getattr(report_agent, "state", None)
    return (
        agent_state is not None
        and getattr(agent_state, "status", None) == "completed"
        and getattr(agent_state, "render_status", None) == "validated"
        and getattr(agent_state, "integrity_validated", None) is True
        and persisted_state.task_id == agent_state.task_id
        and persisted_state.query == agent_state.query
    )


def _output_artifact_snapshot() -> frozenset[Path]:
    output_dir = (
        report_coordinator.project_root / settings.OUTPUT_DIR
    ).resolve()
    try:
        return frozenset(path.resolve() for path in output_dir.iterdir() if path.is_file())
    except FileNotFoundError:
        return frozenset()


def _is_formal_artifact(path: Path, suffix: str) -> bool:
    name = path.name.casefold()
    name_parts = name.split(".")
    return (
        not name.startswith(".")
        and path.suffix.casefold() == suffix
        and "tmp" not in name_parts
        and "temp" not in name_parts
    )


def _formal_output_artifact(value: Any, suffix: str) -> Path | None:
    if type(value) is not str or not value:
        return None
    candidate = Path(value).resolve()
    allowed_dir = (
        report_coordinator.project_root / settings.OUTPUT_DIR
    ).resolve()
    try:
        candidate.relative_to(allowed_dir)
    except ValueError:
        return None
    return candidate if _is_formal_artifact(candidate, suffix) else None


def _owned_result_paths(
    result: Dict[str, Any],
    task: ReportTask,
    preexisting: frozenset[Path],
) -> tuple[Path, ...]:
    if type(result) is not dict:
        return ()
    owned = []
    try:
        run_token = publication_run_token(task.run_id)
    except ValueError:
        return ()
    for key, suffix in (("report_filepath", ".html"), ("state_filepath", ".json")):
        candidate = _formal_output_artifact(result.get(key), suffix)
        if (
            candidate is None
            or run_token not in candidate.name
            or candidate in preexisting
        ):
            continue
        owned.append(candidate)
    return tuple(owned)


def _cleanup_owned_artifacts(paths: tuple[Path, ...]) -> None:
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.exception("Failed to clean owned report artifact path={}", path)


def run_report_generation(
    task: ReportTask,
    query: str,
    input_bundle: ReportInputBundle,
    custom_template: str = "",
):
    """在后台线程中运行报告生成"""
    global current_task, generation_in_progress
    owned_paths: tuple[Path, ...] = ()
    preexisting_artifacts: frozenset[Path] = frozenset()
    try:
        with task_lock:
            if current_task is None or current_task is task:
                current_task = task
            generation_in_progress = True
        preexisting_artifacts = _output_artifact_snapshot()
        with task_lock:
            task.update_status("running", 10)

        def on_progress(event):
            with task_lock:
                if task.status == "running":
                    task.update_section_progress(event)

        generation_result = report_agent.generate_report(
            **_agent_generate_kwargs(
                task, query, input_bundle, custom_template, on_progress
            )
        )
        owned_paths = _owned_result_paths(
            generation_result, task, preexisting_artifacts
        )
        if not _agent_publication_validated(generation_result, task, query):
            raise ReportEngineError(
                "REPORT_NOT_READY",
                "report agent did not complete validated publication",
            )

        with task_lock:
            if task.status == "cancelled":
                cancelled = True
            else:
                cancelled = False
                manifest_store.mark_completed(
                    task.run_id,
                    "report",
                    query=query,
                    report_path=generation_result["report_filepath"],
                    state_path=generation_result["state_filepath"],
                    completed_paragraphs=1,
                    total_paragraphs=1,
                )
                task.html_content = generation_result["html_content"]
                task.report_file_path = generation_result["report_filepath"]
                task.report_file_relative_path = generation_result["report_relative_path"]
                task.report_file_name = generation_result["report_filename"]
                task.state_file_path = generation_result["state_filepath"]
                task.state_file_relative_path = generation_result["state_relative_path"]
                task.report_validated = True
                task.manifest_path = _safe_manifest_path(task.run_id)
                task.update_status("completed", 100)
        if cancelled:
            _cleanup_owned_artifacts(owned_paths)
            _mark_report_manifest_failed(task, query, "REPORT_CANCELLED")
            return

    except ReportEngineError as exc:
        logger.error(
            "Report generation failed code={} task_id={}", exc.code, task.task_id
        )
        _cleanup_owned_artifacts(owned_paths)
        with task_lock:
            if task.status == "cancelled":
                _mark_report_manifest_failed(task, query, "REPORT_CANCELLED")
                return
            task.html_content = ""
            task.report_file_path = ""
            task.report_file_relative_path = ""
            task.report_file_name = ""
            task.state_file_path = ""
            task.state_file_relative_path = ""
            task.report_validated = False
            task.update_status(
                "error", task.progress, str(exc), error_code=exc.code
            )
        _mark_report_manifest_failed(task, query, exc.code)
    except Exception:
        logger.exception("Unexpected report generation failure task_id={}", task.task_id)
        _cleanup_owned_artifacts(owned_paths)
        with task_lock:
            if task.status == "cancelled":
                _mark_report_manifest_failed(task, query, "REPORT_CANCELLED")
                return
            task.html_content = ""
            task.report_file_path = ""
            task.report_file_relative_path = ""
            task.report_file_name = ""
            task.state_file_path = ""
            task.state_file_relative_path = ""
            task.report_validated = False
            task.update_status(
                "error",
                task.progress,
                "报告生成失败",
                error_code="RUNTIME_FAILURE",
            )
        _mark_report_manifest_failed(task, query, "RUNTIME_FAILURE")
    finally:
        with task_lock:
            generation_in_progress = False


@report_bp.route('/status', methods=['GET'])
def get_status():
    """获取Report Engine状态"""
    try:
        run_id = str(request.args.get("run_id") or "").strip()
        query = str(request.args.get("query") or "").strip()
        if not run_id:
            return jsonify({
                'success': True,
                'initialized': report_agent is not None,
                'engines_ready': False,
                'run_status': 'run_id_required',
                'files_found': [],
                'missing_files': [],
                'current_task': None,
            })
        if not query:
            return jsonify({
                'success': False,
                'error_code': 'QUERY_REQUIRED',
                'error': '缺少当前任务 query',
            }), 400
        inspection = report_coordinator.inspect_dependencies(run_id, query)
        report_manifest = manifest_store.load(run_id, "report")
        run_status = (
            f"report_{report_manifest.status}"
            if report_manifest is not None
            else inspection.status
        )

        return jsonify({
            'success': True,
            'initialized': report_agent is not None,
            'engines_ready': inspection.ready,
            'run_status': run_status,
            'error_code': inspection.error_code,
            'files_found': [
                f"{engine}: {path}"
                for engine, path in inspection.report_paths.items()
            ],
            'missing_files': list(inspection.pending_engines),
            'current_task': _task_for_run(run_id),
        })
    except RunStateError as e:
        return jsonify({'success': False, 'error_code': e.code, 'error': str(e)}), 400
    except Exception:
        logger.exception("Unexpected Report Engine status failure")
        return _runtime_failure_response("获取报告状态失败")


@report_bp.route('/generate', methods=['POST'])
def generate_report():
    """开始生成报告"""
    global current_task, generation_in_progress

    try:
        # 获取请求参数
        data = request.get_json() or {}
        run_id = str(data.get('run_id') or '').strip()
        query = str(data.get('query') or '').strip()
        custom_template = data.get('custom_template', '')
        if not run_id:
            return jsonify({
                'success': False,
                'error_code': 'RUN_ID_REQUIRED',
                'error': '缺少当前任务 run_id',
            }), 400
        if not query:
            return jsonify({
                'success': False,
                'error_code': 'QUERY_REQUIRED',
                'error': '缺少当前任务 query',
            }), 400
        if not isinstance(custom_template, str):
            return jsonify({
                'success': False,
                'error_code': 'CUSTOM_TEMPLATE_INVALID',
                'error': '自定义模板格式无效',
            }), 400

        # 检查Report Engine是否初始化
        if not report_agent:
            return jsonify({
                'success': False,
                'error': 'Report Engine未初始化'
            }), 500

        with task_lock:
            if generation_in_progress:
                return jsonify({
                    'success': False,
                    'error_code': 'REPORT_ENGINE_BUSY',
                    'error': '已有报告生成任务在运行中',
                    'current_task': current_task.to_dict() if current_task else None,
                }), 409

        inspection = report_coordinator.inspect_dependencies(run_id, query)
        if not inspection.ready:
            return jsonify({
                'success': False,
                'error_code': inspection.error_code or 'RUN_INCOMPLETE',
                'error': inspection.error_message or '当前任务输入文件未准备就绪',
                'missing_files': list(inspection.pending_engines),
            }), 409
        input_bundle = report_coordinator.load_inputs(run_id, query)

        with task_lock:
            existing = manifest_store.load(run_id, "report")
            if existing is not None:
                if existing.query != query:
                    return jsonify({
                        'success': False,
                        'error_code': 'REPORT_QUERY_MISMATCH',
                        'error': '最终报告任务查询不一致',
                    }), 409
                if existing.status in {'running', 'completed'}:
                    return jsonify({
                        'success': True,
                        'task_id': run_id,
                        'message': '最终报告任务已存在',
                        'task': _task_for_run(run_id),
                    })
                return jsonify({
                    'success': False,
                    'error_code': existing.error_code,
                    'error': existing.error_message or '最终报告任务已失败',
                    'task': _manifest_task(existing),
                }), 409
            if generation_in_progress or (
                current_task and current_task.status == "running"
            ):
                return jsonify({
                    'success': False,
                    'error_code': 'REPORT_ENGINE_BUSY',
                    'error': '已有报告生成任务在运行中',
                    'current_task': current_task.to_dict(),
                }), 409
            manifest_store.create_running(run_id, "report", query, total_paragraphs=1)
            task = ReportTask(query, run_id, custom_template)
            current_task = task
            generation_in_progress = True

        clear_report_log()

        # 在后台线程中运行报告生成
        thread = threading.Thread(
            target=run_report_generation,
            args=(task, query, input_bundle, custom_template),
            daemon=True
        )
        try:
            thread.start()
        except Exception:
            with task_lock:
                current_task = task
                task.update_status(
                    "error",
                    task.progress,
                    "报告生成失败",
                    error_code="RUNTIME_FAILURE",
                )
                generation_in_progress = False
                _mark_report_manifest_failed(task, query, "RUNTIME_FAILURE")
            raise

        return jsonify({
            'success': True,
            'task_id': run_id,
            'message': '报告生成已启动',
            'task': task.to_dict()
        })

    except RunStateError as exc:
        return jsonify({
            'success': False,
            'error_code': exc.code,
            'error': str(exc),
        }), 400
    except Exception:
        logger.exception("Unexpected report generation request failure")
        return jsonify({
            'success': False,
            'error_code': 'RUNTIME_FAILURE',
            'error': '报告生成请求失败',
        }), 500


@report_bp.route('/progress/<task_id>', methods=['GET'])
def get_progress(task_id: str):
    """获取报告生成进度"""
    try:
        task = _task_for_run(task_id)
        if task is None:
            return jsonify({
                'success': False,
                'error_code': 'TASK_NOT_FOUND',
                'error': '最终报告任务不存在',
            }), 404

        return jsonify({
            'success': True,
            'task': task,
        })
    except RunStateError as e:
        return jsonify({'success': False, 'error_code': e.code, 'error': str(e)}), 400
    except Exception:
        logger.exception("Unexpected report progress failure")
        return _runtime_failure_response("获取报告进度失败")


@report_bp.route('/result/<task_id>', methods=['GET'])
def get_result(task_id: str):
    """获取报告生成结果"""
    try:
        with task_lock:
            memory_task = (
                current_task
                if current_task is not None and current_task.run_id == task_id
                else None
            )
            if memory_task is not None and not (
                memory_task.status == "completed"
                and memory_task.report_validated
                and memory_task.html_content
            ):
                return _report_not_ready()
        _, _, html_content = _load_completed_report(task_id)

        return Response(
            html_content,
            mimetype='text/html'
        )
    except RunStateError:
        return _report_not_ready()
    except Exception:
        logger.exception("Unexpected report result failure")
        return _runtime_failure_response("获取报告结果失败")


@report_bp.route('/result/<task_id>/json', methods=['GET'])
def get_result_json(task_id: str):
    """获取报告生成结果（JSON格式）"""
    try:
        with task_lock:
            memory_task = (
                current_task
                if current_task is not None and current_task.run_id == task_id
                else None
            )
            if memory_task is not None and not (
                memory_task.status == "completed"
                and memory_task.report_validated
                and memory_task.html_content
            ):
                return _report_not_ready()
        manifest, _, html_content = _load_completed_report(task_id)

        return jsonify({
            'success': True,
            'task': _manifest_task(manifest),
            'html_content': html_content,
        })
    except RunStateError:
        return _report_not_ready()
    except Exception:
        logger.exception("Unexpected report JSON result failure")
        return _runtime_failure_response("获取报告结果失败")


@report_bp.route('/download/<task_id>', methods=['GET'])
def download_report(task_id: str):
    """下载已生成的报告HTML文件"""
    try:
        with task_lock:
            memory_task = (
                current_task
                if current_task is not None and current_task.run_id == task_id
                else None
            )
            if memory_task is not None and not memory_task.report_file_ready:
                return _report_not_ready()
        manifest, report_path, _ = _load_completed_report(task_id)
        download_name = report_path.name
        return send_file(
            report_path,
            mimetype='text/html',
            as_attachment=True,
            download_name=download_name
        )
    except RunStateError:
        return _report_not_ready()
    except Exception:
        logger.exception("Unexpected report download failure")
        return _runtime_failure_response("下载报告失败")


@report_bp.route('/cancel/<task_id>', methods=['POST'])
def cancel_task(task_id: str):
    """取消报告生成任务"""
    global current_task

    try:
        with task_lock:
            if current_task and current_task.task_id == task_id:
                if current_task.status != "running":
                    return jsonify({
                        'success': False,
                        'error_code': 'REPORT_NOT_CANCELLABLE',
                        'error': '报告任务已结束，无法取消',
                    }), 409
                current_task.update_status(
                    "cancelled",
                    current_task.progress,
                    "用户取消任务",
                    error_code="REPORT_CANCELLED",
                )
                current_task.html_content = ""
                current_task.report_file_path = ""
                current_task.report_file_relative_path = ""
                current_task.report_file_name = ""
                current_task.report_validated = False
                existing = manifest_store.load(task_id, "report")
                if existing is not None and existing.status == "running":
                    manifest_store.mark_failed(
                        task_id,
                        "report",
                        query=existing.query,
                        error_code="REPORT_CANCELLED",
                        error_message="用户取消任务",
                    )
                return jsonify({
                    'success': True,
                    'message': '任务已取消'
                })
            else:
                return jsonify({
                    'success': False,
                    'error': '任务不存在或无法取消'
                }), 404

    except Exception:
        logger.exception("Unexpected report cancellation failure")
        return _runtime_failure_response("取消报告任务失败")


@report_bp.route('/templates', methods=['GET'])
def get_templates():
    """获取可用模板列表"""
    try:
        if not report_agent:
            return jsonify({
                'success': False,
                'error_code': 'RUNTIME_FAILURE',
                'error': 'Report Engine未初始化'
            }), 500

        template_dir = settings.TEMPLATE_DIR
        templates = []

        if os.path.exists(template_dir):
            for filename in os.listdir(template_dir):
                if filename.endswith('.md'):
                    template_path = os.path.join(template_dir, filename)
                    try:
                        with open(template_path, 'r', encoding='utf-8') as f:
                            content = f.read()

                        templates.append({
                            'name': filename.replace('.md', ''),
                            'filename': filename,
                            'description': content.split('\n')[0] if content else '无描述',
                            'size': len(content)
                        })
                    except Exception as e:
                        logger.exception(f"读取模板失败 {filename}: {str(e)}")
                        raise

        return jsonify({
            'success': True,
            'templates': templates,
            'template_dir': template_dir
        })

    except Exception:
        logger.exception("Unexpected report template listing failure")
        return _runtime_failure_response("获取报告模板失败")


# 错误处理
@report_bp.errorhandler(404)
def not_found(error):
    logger.exception(f"API端点不存在: {str(error)}")
    return jsonify({
        'success': False,
        'error': 'API端点不存在'
    }), 404


@report_bp.errorhandler(500)
def internal_error(error):
    logger.exception(f"服务器内部错误: {str(error)}")
    return jsonify({
        'success': False,
        'error_code': 'RUNTIME_FAILURE',
        'error': '服务器内部错误'
    }), 500


def clear_report_log():
    """清空report.log文件"""
    try:
        log_file = settings.LOG_FILE
        with open(log_file, 'w', encoding='utf-8') as f:
            f.write('')
        logger.info(f"已清空日志文件: {log_file}")
    except Exception:
        logger.exception("Failed to clear report log")
        return False
    return True


@report_bp.route('/log', methods=['GET'])
def get_report_log():
    """获取report.log内容"""
    try:
        raw_log, cursor = _read_report_log_tail(settings.LOG_FILE)
        return jsonify(_report_log_payload(raw_log, cursor))
        
    except Exception:
        logger.exception("Failed to read report log")
        return _runtime_failure_response("读取日志失败")


@report_bp.route('/log/clear', methods=['POST'])
def clear_log():
    """手动清空日志"""
    try:
        if not clear_report_log():
            return _runtime_failure_response("清空日志失败")
        return jsonify({
            'success': True,
            'message': '日志已清空'
        })
    except Exception:
        logger.exception("Failed to clear report log")
        return _runtime_failure_response("清空日志失败")
