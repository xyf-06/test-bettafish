#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Async job helpers for BettaFish MCP wrappers.

These helpers let the MCP layer start long-running engine jobs in the
background and poll them later without blocking the MCP request itself.
"""

from __future__ import annotations

import glob
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from InsightEngine.utils.query_contract import QueryContract, QueryContractAmbiguousError
from mcp_server.crawl_contracts import parse_query_contract_payload
from mcp_server.error_codes import (
    INVALID_QUERY_CONTRACT,
    QUERY_CONTRACT_AMBIGUOUS,
    InvalidCrawlRequest,
    StructuredCrawlError,
)


JOB_DIR_NAME = ".mcp_jobs"
DEFAULT_ASYNC_TIMEOUT_SEC = 3600
REPORT_SUFFIXES = {".md", ".html", ".json", ".txt"}
JSON_REPLACE_RETRY_COUNT = 5
JSON_REPLACE_RETRY_DELAY_SEC = 0.05


def _query_contract_payload(contract: Optional[QueryContract]) -> Optional[Dict[str, Any]]:
    """Return a JSON-safe payload for a validated contract."""
    if contract is None:
        return None
    if not isinstance(contract, QueryContract):
        raise InvalidCrawlRequest(INVALID_QUERY_CONTRACT, "query_contract must be a QueryContract")
    payload = contract.to_payload()
    json.dumps(payload, ensure_ascii=False)
    return payload


def _query_contract_from_payload(payload: Optional[Dict[str, Any]]) -> Optional[QueryContract]:
    """Rebuild a contract at a process boundary and preserve stable errors."""
    if payload is None:
        return None
    try:
        return QueryContract.from_payload(payload)
    except (TypeError, ValueError) as exc:
        raise InvalidCrawlRequest(INVALID_QUERY_CONTRACT, str(exc)) from exc


def _validate_engine_contract(
    engine: str,
    query: str,
    query_contract_payload: Optional[Dict[str, Any]],
) -> Optional[QueryContract]:
    """Validate the optional contract before any worker/engine process starts."""
    normalized_engine = (engine or "query").lower()
    if query_contract_payload is not None and normalized_engine != "insight":
        raise InvalidCrawlRequest(
            INVALID_QUERY_CONTRACT,
            "query_contract is only supported for the insight engine",
        )
    if query_contract_payload is not None:
        try:
            contract = parse_query_contract_payload(
                query_contract_payload,
                require_platforms=True,
                original_query_fallback=query,
            )
        except InvalidCrawlRequest:
            raise
        except (TypeError, ValueError) as exc:
            raise InvalidCrawlRequest(INVALID_QUERY_CONTRACT, str(exc)) from exc
        if contract.original_query.strip() != str(query or "").strip():
            raise InvalidCrawlRequest(
                INVALID_QUERY_CONTRACT,
                "query_contract.original_query must match query",
            )
        return contract
    if normalized_engine != "insight":
        return None
    try:
        return QueryContract.from_query(query)
    except QueryContractAmbiguousError as exc:
        raise StructuredCrawlError(QUERY_CONTRACT_AMBIGUOUS, str(exc)) from exc


def _now_iso() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def _job_dir(project_root: Path) -> Path:
    job_dir = project_root / JOB_DIR_NAME
    job_dir.mkdir(parents=True, exist_ok=True)
    return job_dir


def _extract_progress_patch(stream_text: str) -> Optional[Dict[str, Any]]:
    latest_patch: Optional[Dict[str, Any]] = None
    for raw_line in stream_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and isinstance(payload.get("_bettafish_progress"), dict):
            latest_patch = payload["_bettafish_progress"]
    return latest_patch


def _read_progress_patch(progress_file: Path) -> Optional[Dict[str, Any]]:
    try:
        if not progress_file.exists():
            return None
        payload = json.loads(progress_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict):
        return payload
    return None


def _job_file(project_root: Path, job_id: str) -> Path:
    return _job_dir(project_root) / f"{job_id}.json"


def _tail_text(path: str, max_chars: int = 4000) -> str:
    if not path or not os.path.isfile(path):
        return ""
    with io.open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()[-int(max_chars) :]


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with io.open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, default=str)
    last_error: Optional[Exception] = None
    for attempt in range(JSON_REPLACE_RETRY_COUNT):
        try:
            os.replace(str(tmp_path), str(path))
            return
        except PermissionError as exc:
            last_error = exc
            if attempt == JSON_REPLACE_RETRY_COUNT - 1:
                raise
            time.sleep(JSON_REPLACE_RETRY_DELAY_SEC)
    if last_error:
        raise last_error


def _read_json(path: Path) -> Dict[str, Any]:
    with io.open(path, "r", encoding="utf-8", errors="replace") as handle:
        return json.load(handle)


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _merge_job_payload(payload: Dict[str, Any], patch: Dict[str, Any]) -> bool:
    changed = False
    for key, value in patch.items():
        if payload.get(key) != value:
            payload[key] = value
            changed = True
    return changed


def _extract_report_path_from_progress(progress_patch: Optional[Dict[str, Any]]) -> Optional[str]:
    if not isinstance(progress_patch, dict):
        return None
    for key in ("report_path", "partial_report_path"):
        value = progress_patch.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _list_reports(project_root: Path, report_dirs: List[str], limit: int = 200) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for directory in report_dirs:
        abs_dir = project_root / directory
        if not abs_dir.is_dir():
            continue
        for root, _, filenames in os.walk(abs_dir):
            root_path = Path(root)
            for name in filenames:
                if Path(name).suffix.lower() not in REPORT_SUFFIXES:
                    continue
                report_path = root_path / name
                try:
                    stat = report_path.stat()
                except OSError:
                    continue
                rows.append(
                    {
                        "path": report_path.relative_to(project_root).as_posix(),
                        "size_bytes": stat.st_size,
                        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                    }
                )
    rows.sort(key=lambda item: item["modified"], reverse=True)
    return rows[: int(limit)]


def _build_engine_script(
    module_name: str,
    query: str,
    save_report: bool,
    engine_name: str,
    emit_result_text: bool = False,
    query_contract_payload: Optional[Dict[str, Any]] = None,
) -> str:
    success_print = (
        f"    print(json.dumps({{'ok': True, 'engine': {engine_name!r}, 'result': result, 'report_path': agent_report_path}}, ensure_ascii=False, default=str), flush=True)\n"
        if emit_result_text
        else f"    print(json.dumps({{'ok': True, 'engine': {engine_name!r}, 'save_report': {bool(save_report)}, 'report_path': agent_report_path}}, ensure_ascii=False, default=str), flush=True)\n"
    )
    if engine_name == "insight":
        contract_import = "from InsightEngine.utils.query_contract import QueryContract\n"
        contract_setup = (
            f"    query_contract = QueryContract.from_payload({query_contract_payload!r})\n"
            if query_contract_payload is not None
            else "    query_contract = None\n"
        )
        research_call = (
            f"    result = agent.research({query!r}, query_contract=query_contract, "
            f"save_report={bool(save_report)})\n"
        )
    else:
        contract_import = ""
        contract_setup = ""
        research_call = f"    result = agent.research({query!r}, save_report={bool(save_report)})\n"

    script = (
        "import json\n"
        "import io\n"
        "import sys\n"
        "import traceback\n"
        "if hasattr(sys.stdout, 'buffer'):\n"
        "    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace', newline='\\n')\n"
        "if hasattr(sys.stderr, 'buffer'):\n"
        "    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace', newline='\\n')\n"
        f"{contract_import}"
        f"from {module_name} import DeepSearchAgent\n"
        "import retry_helper\n"
        "retry_helper.LLM_RETRY_CONFIG.max_retries = 0\n"
        "retry_helper.LLM_RETRY_CONFIG.initial_delay = 0.0\n"
        "retry_helper.LLM_RETRY_CONFIG.max_delay = 0.0\n"
        "def _safe_close(agent):\n"
        "    close_method = getattr(agent, 'close', None)\n"
        "    if callable(close_method):\n"
        "        try:\n"
        "            close_method()\n"
        "        except Exception:\n"
        "            traceback.print_exc(file=sys.stderr)\n"
        "try:\n"
        "    agent = DeepSearchAgent()\n"
        f"{contract_setup}"
        f"{research_call}"
        "    agent_report_path = getattr(agent, 'last_report_path', None)\n"
        "    _safe_close(agent)\n"
    )
    script += success_print
    script += (
        "except Exception as exc:\n"
        "    if 'agent' in locals():\n"
        "        _safe_close(agent)\n"
        "    payload = {\n"
        "        'ok': False,\n"
        f"        'engine': {engine_name!r},\n"
        "        'error_type': type(exc).__name__,\n"
        "        'error_module': type(exc).__module__,\n"
        "        'message': str(exc),\n"
        "        'repr': repr(exc),\n"
        "        'request_url': str(getattr(getattr(exc, 'request', None), 'url', '')),\n"
        "        'cause_type': type(exc.__cause__).__name__ if exc.__cause__ else '',\n"
        "        'cause_module': type(exc.__cause__).__module__ if exc.__cause__ else '',\n"
        "        'cause_message': str(exc.__cause__) if exc.__cause__ else '',\n"
        "        'traceback': traceback.format_exc(),\n"
        "    }\n"
        "    print(json.dumps(payload, ensure_ascii=False, default=str), file=sys.stderr)\n"
        "    sys.exit(1)\n"
    )
    return script


def execute_engine_sync(
    project_root: Path,
    engine_command: List[str],
    report_dirs: List[str],
    engine: str,
    query: str,
    save_report: bool = True,
    timeout_sec: int = 900,
    emit_result_text: bool = False,
    before_report_paths: Optional[List[str]] = None,
    on_tick: Optional[Any] = None,
    poll_interval_sec: float = 2.0,
    query_contract_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    engine = (engine or "query").lower()
    module_map = {
        "query": "QueryEngine.agent",
        "media": "MediaEngine.agent",
        "insight": "InsightEngine.agent",
    }
    if engine not in module_map:
        raise ValueError("engine must be one of: query, media, insight")

    contract = _validate_engine_contract(engine, query, query_contract_payload)
    normalized_contract_payload = _query_contract_payload(contract) if engine == "insight" else None
    script = _build_engine_script(
        module_map[engine],
        query,
        save_report,
        engine,
        emit_result_text=emit_result_text,
        query_contract_payload=normalized_contract_payload,
    )
    child_env = os.environ.copy()
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    child_env.setdefault("PYTHONUTF8", "1")

    before_report_paths = list(before_report_paths or [])
    deadline = time.monotonic() + float(timeout_sec)
    progress_file = _job_dir(project_root) / f"progress_{uuid.uuid4().hex}.json"
    child_env["BETTAFISH_PROGRESS_FILE"] = str(progress_file)

    with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as stdout_handle, tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as stderr_handle:
        proc = subprocess.Popen(
            engine_command + ["-c", script],
            cwd=str(project_root),
            stdout=stdout_handle,
            stderr=stderr_handle,
            env=child_env,
        )
        stdout_pos = 0
        try:
            while True:
                returncode = proc.poll()
                stdout_handle.seek(stdout_pos)
                incremental_stdout = stdout_handle.read().decode("utf-8", "replace")
                stdout_pos = stdout_handle.tell()
                progress_patch = _read_progress_patch(progress_file) or _extract_progress_patch(incremental_stdout)
                progress_report_path = _extract_report_path_from_progress(progress_patch)
                if on_tick:
                    patch = {
                        "heartbeat_at": _now_iso(),
                        "phase": "researching",
                        "status_detail": "running",
                        "progress": 10,
                    }
                    if progress_patch:
                        patch.update(progress_patch)
                    if progress_report_path:
                        patch.update(
                            {
                                "partial_report_path": progress_report_path,
                                "phase": "finalizing",
                                "status_detail": "report_generated",
                                "progress": max(int(patch.get("progress", 10)), 95),
                            }
                        )
                    on_tick(patch)
                if returncode is not None:
                    break
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(proc.args, int(timeout_sec))
                time.sleep(float(poll_interval_sec))

            stdout_handle.seek(0)
            stderr_handle.seek(0)
            out = stdout_handle.read().decode("utf-8", "replace")
            err = stderr_handle.read().decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            stdout_handle.seek(0)
            stderr_handle.seek(0)
            out = stdout_handle.read().decode("utf-8", "replace")
            err = stderr_handle.read().decode("utf-8", "replace")
            raise
        finally:
            _safe_unlink(progress_file)

    reports_after_run = _list_reports(project_root, report_dirs, limit=10)

    parsed_output: Optional[Dict[str, Any]] = None
    for candidate in reversed([line.strip() for line in out.splitlines() if line.strip()]):
        try:
            maybe = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(maybe, dict) and maybe.get("ok") is True:
            parsed_output = maybe
            break

    result = {
        "engine": engine,
        "python_command": engine_command,
        "returncode": proc.returncode,
        "stdout_tail": out[-12000:],
        "stderr_tail": err[-12000:],
        "reports_after_run": reports_after_run,
        "result_text": parsed_output.get("result") if parsed_output else None,
        "reported_report_path": parsed_output.get("report_path") if parsed_output else None,
    }

    if proc.returncode != 0:
        detail = None
        for candidate in reversed([line.strip() for line in err.splitlines() if line.strip()]):
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and parsed.get("ok") is False:
                detail = parsed
                break
        if detail:
            request_url = detail.get("request_url") or ""
            cause_module = detail.get("cause_module") or ""
            cause_type = detail.get("cause_type") or ""
            cause_message = detail.get("cause_message") or ""
            lines = [
                "Engine execution failed.",
                f"{detail.get('error_module', '')}.{detail.get('error_type', 'Exception')}: {detail.get('message', '')}".strip(),
            ]
            if request_url:
                lines.append(f"Request URL: {request_url}")
            if cause_module or cause_type or cause_message:
                lines.append(f"Cause: {cause_module}.{cause_type}: {cause_message}".strip())
            raise RuntimeError("\n".join(lines))
        raise RuntimeError(
            "Engine execution failed with return code %s.\nstdout_tail:\n%s\nstderr_tail:\n%s"
            % (proc.returncode, result["stdout_tail"], result["stderr_tail"])
        )
    return result


def _find_new_report_path(
    project_root: Path,
    report_dirs: List[str],
    before_report_paths: List[str],
) -> Optional[str]:
    before_set = set(before_report_paths or [])
    after = _list_reports(project_root, report_dirs, limit=200)
    for item in after:
        if item["path"] not in before_set:
            return item["path"]
    return None


def _resolve_report_path(
    project_root: Path,
    report_dirs: List[str],
    before_report_paths: List[str],
) -> Optional[str]:
    report_path = _find_new_report_path(project_root, report_dirs, before_report_paths)
    if report_path:
        return report_path
    after = _list_reports(project_root, report_dirs, limit=200)
    return after[0]["path"] if after else None


def _report_size_info(project_root: Path, report_path: Optional[str]) -> Dict[str, Any]:
    if not report_path:
        return {"exists": False, "size_bytes": None}
    abs_path = project_root / report_path
    try:
        stat = abs_path.stat()
    except OSError:
        return {"exists": False, "size_bytes": None}
    return {"exists": True, "size_bytes": stat.st_size}


def start_engine_job(
    project_root: Path,
    report_dirs: List[str],
    engine_command: List[str],
    engine: str,
    query: str,
    save_report: bool = True,
    timeout_sec: int = DEFAULT_ASYNC_TIMEOUT_SEC,
    query_contract_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    project_root = project_root.resolve()
    contract = _validate_engine_contract(engine, query, query_contract_payload)
    normalized_contract_payload = _query_contract_payload(contract) if contract is not None else None
    normalized_engine = (engine or "query").lower()
    contract_source = None
    if normalized_engine == "insight":
        contract_source = "explicit" if query_contract_payload is not None else "legacy_text"
    job_id = f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
    job_path = _job_file(project_root, job_id)
    log_dir = _job_dir(project_root)
    stdout_log = str(log_dir / f"{job_id}.stdout.log")
    stderr_log = str(log_dir / f"{job_id}.stderr.log")

    payload = {
        "job_id": job_id,
        "status": "queued",
        "created_at": _now_iso(),
        "started_at": None,
        "completed_at": None,
        "heartbeat_at": None,
        "phase": "queued",
        "status_detail": "queued",
        "progress": 0,
        "engine": normalized_engine,
        "query": query,
        "query_contract": normalized_contract_payload,
        "contract_source": contract_source,
        "save_report": bool(save_report),
        "timeout_sec": int(timeout_sec),
        "project_root": str(project_root),
        "report_dirs": report_dirs,
        "engine_command": engine_command,
        "before_report_paths": [row["path"] for row in _list_reports(project_root, report_dirs, limit=200)],
        "report_path": None,
        "partial_report_path": None,
        "result_preview": None,
        "error": None,
        "worker_pid": None,
        "stdout_log": stdout_log,
        "stderr_log": stderr_log,
        "_last_observed_report_size": None,
        "_stable_report_size_polls": 0,
    }
    _write_json(job_path, payload)

    child_env = os.environ.copy()
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    child_env.setdefault("PYTHONUTF8", "1")

    worker_script = (
        "import sys\n"
        "import io\n"
        "if hasattr(sys.stdout, 'buffer'):\n"
        "    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace', newline='\\n')\n"
        "if hasattr(sys.stderr, 'buffer'):\n"
        "    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace', newline='\\n')\n"
        "from mcp_server.bettafish_async_jobs import run_job_from_file\n"
        "run_job_from_file(sys.argv[1])\n"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(stdout_log, "a", encoding="utf-8") as stdout_handle, open(stderr_log, "a", encoding="utf-8") as stderr_handle:
        proc = subprocess.Popen(
            engine_command + ["-c", worker_script, str(job_path)],
            cwd=str(project_root),
            stdout=stdout_handle,
            stderr=stderr_handle,
            env=child_env,
            creationflags=creationflags,
        )

    payload["worker_pid"] = proc.pid
    _write_json(job_path, payload)
    return {
        "job_id": job_id,
        "status": payload["status"],
        "created_at": payload["created_at"],
        "engine": payload["engine"],
        "save_report": payload["save_report"],
        "timeout_sec": payload["timeout_sec"],
        "worker_pid": payload["worker_pid"],
    }


def run_job_from_file(job_file: str) -> None:
    job_path = Path(job_file)
    payload = _read_json(job_path)
    project_root = Path(payload["project_root"]).resolve()
    report_dirs = list(payload.get("report_dirs") or [])

    payload["status"] = "running"
    payload["started_at"] = _now_iso()
    payload["error"] = None
    payload["heartbeat_at"] = _now_iso()
    payload["phase"] = "initializing"
    payload["status_detail"] = "starting"
    payload["progress"] = 1
    _write_json(job_path, payload)

    try:
        engine = payload.get("engine", "query")
        query = payload.get("query", "")
        raw_contract_payload = payload.get("query_contract")
        contract = _validate_engine_contract(engine, query, raw_contract_payload)
        if (engine or "query").lower() == "insight":
            payload["query_contract"] = _query_contract_payload(contract)
            payload.setdefault(
                "contract_source",
                "explicit" if raw_contract_payload is not None else "legacy_text",
            )
            _write_json(job_path, payload)

        def on_tick(patch: Dict[str, Any]) -> None:
            if _merge_job_payload(payload, patch):
                _write_json(job_path, payload)

        result = execute_engine_sync(
            project_root=project_root,
            engine_command=list(payload["engine_command"]),
            report_dirs=report_dirs,
            engine=engine,
            query=query,
            save_report=bool(payload.get("save_report", True)),
            timeout_sec=int(payload.get("timeout_sec", DEFAULT_ASYNC_TIMEOUT_SEC)),
            emit_result_text=False,
            before_report_paths=payload.get("before_report_paths", []),
            on_tick=on_tick,
            query_contract_payload=payload.get("query_contract"),
        )
        report_path = result.get("reported_report_path") or _resolve_report_path(
            project_root,
            report_dirs,
            payload.get("before_report_paths", []),
        )
        payload["status"] = "completed"
        payload["completed_at"] = _now_iso()
        payload["heartbeat_at"] = _now_iso()
        payload["phase"] = "completed"
        payload["status_detail"] = "completed"
        payload["progress"] = 100
        payload["report_path"] = report_path
        payload["partial_report_path"] = report_path or payload.get("partial_report_path")
        if report_path:
            abs_report = project_root / report_path
            with io.open(abs_report, "r", encoding="utf-8", errors="replace") as handle:
                payload["result_preview"] = handle.read(4000)
        else:
            payload["result_preview"] = None
        payload["result_meta"] = {
            "returncode": result.get("returncode"),
            "reports_after_run": result.get("reports_after_run"),
        }
    except subprocess.TimeoutExpired:
        payload["status"] = "failed"
        payload["completed_at"] = _now_iso()
        payload["heartbeat_at"] = _now_iso()
        payload["phase"] = "failed"
        payload["status_detail"] = "timed_out"
        payload["error"] = {
            "type": "TimeoutExpired",
            "message": "Engine job timed out.",
            "traceback": traceback.format_exc(),
        }
    except Exception as exc:
        payload["status"] = "failed"
        payload["completed_at"] = _now_iso()
        payload["heartbeat_at"] = _now_iso()
        payload["phase"] = "failed"
        payload["status_detail"] = "failed"
        payload["error"] = {
            "code": getattr(exc, "code", None),
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": traceback.format_exc(),
        }

    _write_json(job_path, payload)


def get_job_status(
    project_root: Path,
    job_id: str,
    include_logs: bool = True,
    log_chars: int = 4000,
) -> Dict[str, Any]:
    project_root = project_root.resolve()
    job_path = _job_file(project_root, job_id)
    if not job_path.is_file():
        raise FileNotFoundError(f"Job not found: {job_id}")

    payload = _read_json(job_path)
    changed = False
    derived_report_path = payload.get("report_path") or payload.get("partial_report_path")
    if not derived_report_path and payload.get("status") == "completed":
        derived_report_path = _find_new_report_path(project_root, payload.get("report_dirs", []), payload.get("before_report_paths", []))
        if derived_report_path:
            if _merge_job_payload(payload, {"partial_report_path": derived_report_path}):
                changed = True

    report_info = _report_size_info(project_root, derived_report_path)
    if report_info["exists"]:
        size_bytes = report_info["size_bytes"]
        stable_polls = int(payload.get("_stable_report_size_polls") or 0)
        if payload.get("_last_observed_report_size") == size_bytes:
            stable_polls += 1
        else:
            stable_polls = 0
        if _merge_job_payload(
            payload,
            {
                "_last_observed_report_size": size_bytes,
                "_stable_report_size_polls": stable_polls,
            },
        ):
            changed = True
        if payload.get("status") == "running":
            derived_detail = "report_ready" if stable_polls >= 1 else "report_generated"
            if _merge_job_payload(
                payload,
                {
                    "phase": "finalizing",
                    "status_detail": derived_detail,
                    "progress": max(int(payload.get("progress") or 0), 95),
                },
            ):
                changed = True

    if changed:
        _write_json(job_path, payload)

    result = {
        "job_id": payload.get("job_id"),
        "status": payload.get("status"),
        "created_at": payload.get("created_at"),
        "started_at": payload.get("started_at"),
        "completed_at": payload.get("completed_at"),
        "heartbeat_at": payload.get("heartbeat_at"),
        "phase": payload.get("phase"),
        "status_detail": payload.get("status_detail"),
        "progress": payload.get("progress"),
        "engine": payload.get("engine"),
        "query": payload.get("query"),
        "query_contract": payload.get("query_contract"),
        "contract_source": payload.get("contract_source"),
        "save_report": payload.get("save_report"),
        "timeout_sec": payload.get("timeout_sec"),
        "worker_pid": payload.get("worker_pid"),
        "report_path": payload.get("report_path"),
        "partial_report_path": payload.get("partial_report_path"),
        "result_preview": payload.get("result_preview"),
        "error": payload.get("error"),
    }
    if include_logs:
        result["stdout_tail"] = _tail_text(payload.get("stdout_log", ""), max_chars=log_chars)
        result["stderr_tail"] = _tail_text(payload.get("stderr_log", ""), max_chars=log_chars)
    return result
