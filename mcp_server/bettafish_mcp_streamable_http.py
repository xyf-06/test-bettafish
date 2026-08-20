#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
BettaFish MCP server with stdio and Streamable HTTP support.

This wrapper exposes the BettaFish project as a reusable MCP server that can
run locally over stdio or remotely over HTTP.
"""

from __future__ import annotations

import argparse
import hmac
import io
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

try:
    from bettafish_async_jobs import (
        DEFAULT_ASYNC_TIMEOUT_SEC,
        _query_contract_payload,
        _validate_engine_contract,
        get_job_status,
        start_engine_job,
    )
except ImportError:
    from mcp_server.bettafish_async_jobs import (
        DEFAULT_ASYNC_TIMEOUT_SEC,
        _query_contract_payload,
        _validate_engine_contract,
        get_job_status,
        start_engine_job,
    )

from mcp_server.tool_registry import lazy_structured_crawl_tools
from mcp_server.error_codes import StructuredCrawlError
from mcp_server.crawl_contracts import engine_tool_schema


DEFAULT_PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SECRET_SUFFIXES = {".key", ".pem", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db"}
SECRET_NAMES = {".env", ".env.local", ".env.production", ".env.development"}
EXCLUDED_DIRS = {".git", "__pycache__", ".venv", "node_modules", "logs", "db_data"}
REPORT_DIRS = [
    "reports",
    "final_reports",
    "query_engine_streamlit_reports",
    "media_engine_streamlit_reports",
    "insight_engine_streamlit_reports",
]

POSITIVE_WORDS = {
    "支持",
    "认可",
    "喜欢",
    "满意",
    "优秀",
    "利好",
    "增长",
    "提升",
    "改善",
    "成功",
    "positive",
    "good",
    "great",
    "excellent",
    "support",
    "like",
    "satisfied",
}
NEGATIVE_WORDS = {
    "反对",
    "质疑",
    "失望",
    "不满",
    "差评",
    "风险",
    "危机",
    "下滑",
    "投诉",
    "失败",
    "negative",
    "bad",
    "poor",
    "risk",
    "crisis",
    "complaint",
    "fail",
}


def _wrap_stdio() -> None:
    if hasattr(sys.stdin, "buffer"):
        sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", newline="\n")


def _default_project_root() -> Path:
    return Path(__file__).resolve().parents[1]


PROJECT_ROOT = Path(os.environ.get("BETTAFISH_PROJECT_ROOT") or _default_project_root()).expanduser().resolve()
DEBUG = os.environ.get("BETTAFISH_MCP_DEBUG", "").lower() in {"1", "true", "yes", "on"}


def configure_project_root(path: Optional[str]) -> None:
    global PROJECT_ROOT
    if path:
        PROJECT_ROOT = Path(path).expanduser().resolve()


def _safe_join(relative_path: Optional[str]) -> Path:
    candidate_input = "." if not relative_path else str(relative_path)
    candidate_path = Path(candidate_input)
    if candidate_path.is_absolute():
        raise ValueError("Path must stay under the project root")

    candidate = (PROJECT_ROOT / candidate_path).resolve()
    try:
        candidate.relative_to(PROJECT_ROOT)
    except ValueError as exc:
        raise ValueError("Path is outside project root") from exc
    return candidate


def _python_in_prefix(prefix: Path) -> Path:
    if os.name == "nt":
        return prefix / "python.exe"
    return prefix / "bin" / "python"


def _conda_base_from_python(python_path: Any) -> Optional[Path]:
    if not python_path:
        return None
    normalized = Path(python_path).expanduser().resolve()
    env_or_root = normalized.parent
    if env_or_root.name.lower() in {"scripts", "bin"}:
        env_or_root = env_or_root.parent
    if env_or_root.parent.name.lower() == "envs":
        return env_or_root.parent.parent
    return env_or_root


def _conda_base_from_executable(conda_exe: Any) -> Optional[Path]:
    if not conda_exe:
        return None
    normalized = Path(conda_exe).expanduser().resolve()
    exe_dir = normalized.parent
    if exe_dir.name.lower() in {"scripts", "condabin", "bin"}:
        return exe_dir.parent
    return exe_dir


def _iter_conda_base_candidates() -> Iterable[Path]:
    seen: set[str] = set()

    def _push(path: Optional[Path]) -> Iterable[Path]:
        if not path:
            return ()
        normalized = str(path.expanduser().resolve())
        if normalized in seen:
            return ()
        seen.add(normalized)
        return (Path(normalized),)

    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        for candidate in _push(_conda_base_from_python(_python_in_prefix(Path(conda_prefix).expanduser()))):
            yield candidate

    conda_exe = os.environ.get("CONDA_EXE")
    if conda_exe:
        for candidate in _push(_conda_base_from_executable(conda_exe)):
            yield candidate

    for candidate in _push(_conda_base_from_python(sys.executable)):
        yield candidate

    for root_name in ["anaconda3", "miniconda3", "mambaforge", "miniforge3", "micromamba"]:
        for candidate in _push(Path.home() / root_name):
            yield candidate


def _iter_conda_executable_candidates() -> Iterable[Path]:
    seen: set[str] = set()

    def _push(path: Any) -> Iterable[Path]:
        if not path:
            return ()
        normalized = str(Path(path).expanduser().resolve())
        if normalized in seen:
            return ()
        seen.add(normalized)
        return (Path(normalized),)

    conda_exe = os.environ.get("CONDA_EXE") or shutil.which("conda")
    if conda_exe:
        for candidate in _push(conda_exe):
            yield candidate

    for base in _iter_conda_base_candidates():
        if os.name == "nt":
            for suffix in [Path("Scripts") / "conda.exe", Path("condabin") / "conda.bat"]:
                for candidate in _push(base / suffix):
                    yield candidate
        else:
            for candidate in _push(base / "bin" / "conda"):
                yield candidate


def _iter_engine_python_candidates() -> Iterable[Path]:
    override = os.environ.get("BETTAFISH_ENGINE_PYTHON")
    if override:
        yield Path(override).expanduser()

    for env_name in [os.environ.get("BETTAFISH_CONDA_ENV", "bettafish"), "bettafish"]:
        if not env_name:
            continue
        for base in _iter_conda_base_candidates():
            yield _python_in_prefix(base / "envs" / env_name)

    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        yield _python_in_prefix(Path(conda_prefix).expanduser())

    if os.name == "nt":
        yield PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
        yield PROJECT_ROOT / "venv" / "Scripts" / "python.exe"
    else:
        yield PROJECT_ROOT / ".venv" / "bin" / "python"
        yield PROJECT_ROOT / "venv" / "bin" / "python"


def _resolve_engine_command() -> List[str]:
    for candidate in _iter_engine_python_candidates():
        try:
            resolved = candidate.expanduser().resolve()
        except OSError:
            continue
        if resolved.is_file():
            return [str(resolved)]

    conda_env = os.environ.get("BETTAFISH_CONDA_ENV", "bettafish")
    if conda_env:
        for conda_exe in _iter_conda_executable_candidates():
            if conda_exe.is_file():
                return [str(conda_exe), "run", "-n", conda_env, "python"]

    return [sys.executable]


def _json_dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _result_text(data: Any) -> Dict[str, Any]:
    if isinstance(data, (dict, list)):
        text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    else:
        text = str(data)
    return {"content": [{"type": "text", "text": text}]}


def _error_text(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": str(message)}], "isError": True}


def _tool_response(data: Any) -> Dict[str, Any]:
    return _result_text(data)


def _list_paths(
    relative_dir: str = ".",
    limit: int = 200,
    max_depth: int = 3,
    include_dirs: bool = False,
) -> List[Dict[str, Any]]:
    start_dir = _safe_join(relative_dir)
    if not start_dir.exists():
        raise FileNotFoundError(relative_dir)

    if start_dir.is_file():
        stat = start_dir.stat()
        return [
            {
                "path": start_dir.relative_to(PROJECT_ROOT).as_posix(),
                "kind": "file",
                "size_bytes": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            }
        ]

    rows: List[Dict[str, Any]] = []
    for root, dirnames, filenames in os.walk(start_dir):
        root_path = Path(root)
        relative_depth = len(root_path.relative_to(start_dir).parts)
        dirnames[:] = [name for name in dirnames if name not in EXCLUDED_DIRS]
        if relative_depth >= max_depth:
            dirnames[:] = []

        if include_dirs and root_path != start_dir:
            stat = root_path.stat()
            rows.append(
                {
                    "path": root_path.relative_to(PROJECT_ROOT).as_posix(),
                    "kind": "dir",
                    "size_bytes": 0,
                    "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                }
            )

        for name in filenames:
            if name in SECRET_NAMES or Path(name).suffix.lower() in SECRET_SUFFIXES:
                continue
            file_path = root_path / name
            try:
                stat = file_path.stat()
            except OSError:
                continue
            rows.append(
                {
                    "path": file_path.relative_to(PROJECT_ROOT).as_posix(),
                    "kind": "file",
                    "size_bytes": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                }
            )

    rows.sort(key=lambda item: item["path"])
    return rows[: int(limit)]


def project_overview() -> Dict[str, Any]:
    engines = {
        "query": _safe_join("QueryEngine/agent.py").exists(),
        "media": _safe_join("MediaEngine/agent.py").exists(),
        "insight": _safe_join("InsightEngine/agent.py").exists(),
        "report": _safe_join("ReportEngine/agent.py").exists(),
        "mindspider": _safe_join("MindSpider/main.py").exists(),
    }
    return {
        "project_root": str(PROJECT_ROOT),
        "engines": engines,
        "report_dirs": REPORT_DIRS,
        "top_level_sample": _list_paths(".", limit=120, max_depth=2, include_dirs=True),
    }


def read_project_file(path: str, max_chars: int = 12000) -> Dict[str, Any]:
    abs_path = _safe_join(path)
    if abs_path.is_dir():
        raise IsADirectoryError(path)

    rel = abs_path.relative_to(PROJECT_ROOT).as_posix()
    if rel == ".env" or rel.startswith(".git/") or "/.git/" in rel:
        raise PermissionError("Refusing to read sensitive project files")
    if any(part in {"logs", "db_data"} for part in abs_path.parts):
        raise PermissionError("Refusing to read sensitive data directories")
    if abs_path.suffix.lower() in SECRET_SUFFIXES:
        raise PermissionError("Refusing to read sensitive binary-like files")

    with io.open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
        content = handle.read(int(max_chars))

    return {
        "path": rel,
        "truncated_to_chars": int(max_chars),
        "content": content,
    }


def list_reports(limit: int = 20) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for directory in REPORT_DIRS:
        abs_dir = _safe_join(directory)
        if not abs_dir.is_dir():
            continue
        for root, _, filenames in os.walk(abs_dir):
            root_path = Path(root)
            for name in filenames:
                if Path(name).suffix.lower() not in {".md", ".html", ".json", ".txt"}:
                    continue
                report_path = root_path / name
                try:
                    stat = report_path.stat()
                except OSError:
                    continue
                rows.append(
                    {
                        "path": report_path.relative_to(PROJECT_ROOT).as_posix(),
                        "size_bytes": stat.st_size,
                        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                    }
                )

    rows.sort(key=lambda item: item["modified"], reverse=True)
    return rows[: int(limit)]


def read_report(path: Optional[str] = None, latest: bool = True, max_chars: int = 12000) -> Dict[str, Any]:
    reports = list_reports(limit=200)
    if latest or not path:
        if not reports:
            return {"message": "No report files found.", "reports": []}
        path = reports[0]["path"]

    abs_path = _safe_join(path)
    if not abs_path.is_file():
        raise FileNotFoundError(path)

    with io.open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
        content = handle.read(int(max_chars))

    return {
        "path": abs_path.relative_to(PROJECT_ROOT).as_posix(),
        "truncated_to_chars": int(max_chars),
        "content": content,
    }


def analyze_sentiment(texts: Any) -> List[Dict[str, Any]]:
    if isinstance(texts, str):
        texts = [texts]

    results: List[Dict[str, Any]] = []
    for text in texts:
        raw = text or ""
        lower = raw.lower()
        pos = sum(1 for word in POSITIVE_WORDS if word in raw or word in lower)
        neg = sum(1 for word in NEGATIVE_WORDS if word in raw or word in lower)
        if pos > neg:
            label = "positive"
        elif neg > pos:
            label = "negative"
        else:
            label = "neutral"
        confidence = 0.5 if pos == neg else min(0.95, 0.55 + 0.1 * abs(pos - neg))
        results.append(
            {
                "text": raw,
                "label": label,
                "confidence": round(confidence, 3),
                "positive_hits": pos,
                "negative_hits": neg,
                "note": "Lightweight lexicon result; use the project model tools after dependencies are installed for model-based prediction.",
            }
        )
    return results


def run_engine_sync(
    engine: str,
    query: str,
    save_report: bool = True,
    timeout_sec: int = 900,
    query_contract: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    engine = (engine or "query").lower()
    module_map = {
        "query": "QueryEngine.agent",
        "media": "MediaEngine.agent",
        "insight": "InsightEngine.agent",
    }
    if engine not in module_map:
        raise ValueError("engine must be one of: query, media, insight")

    contract = _validate_engine_contract(engine, query, query_contract)
    contract_payload = _query_contract_payload(contract) if engine == "insight" else None
    contract_import = (
        "from InsightEngine.utils.query_contract import QueryContract\n"
        if engine == "insight"
        else ""
    )
    contract_setup = (
        f"    query_contract = QueryContract.from_payload({contract_payload!r})\n"
        if engine == "insight"
        else ""
    )
    research_call = (
        f"    result = agent.research({query!r}, query_contract=query_contract, save_report={bool(save_report)})\n"
        if engine == "insight"
        else f"    result = agent.research({query!r}, save_report={bool(save_report)})\n"
    )

    script = (
        "import json\n"
        "import sys\n"
        "import traceback\n"
        "from {module} import DeepSearchAgent\n"
        "{contract_import}"
        "import retry_helper\n"
        "retry_helper.LLM_RETRY_CONFIG.max_retries = 0\n"
        "retry_helper.LLM_RETRY_CONFIG.initial_delay = 0.0\n"
        "retry_helper.LLM_RETRY_CONFIG.max_delay = 0.0\n"
        "try:\n"
        "    agent = DeepSearchAgent()\n"
        "{contract_setup}"
        "{research_call}"
        "    print(json.dumps({{'ok': True, 'engine': {engine!r}, 'result': result}}, ensure_ascii=False, default=str))\n"
        "except Exception as exc:\n"
        "    payload = {{\n"
        "        'ok': False,\n"
        "        'engine': {engine!r},\n"
        "        'error_type': type(exc).__name__,\n"
        "        'error_module': type(exc).__module__,\n"
        "        'message': str(exc),\n"
        "        'repr': repr(exc),\n"
        "        'request_url': str(getattr(getattr(exc, 'request', None), 'url', '')),\n"
        "        'cause_type': type(exc.__cause__).__name__ if exc.__cause__ else '',\n"
        "        'cause_module': type(exc.__cause__).__module__ if exc.__cause__ else '',\n"
        "        'cause_message': str(exc.__cause__) if exc.__cause__ else '',\n"
        "        'traceback': traceback.format_exc(),\n"
        "    }}\n"
        "    print(json.dumps(payload, ensure_ascii=False, default=str), file=sys.stderr)\n"
        "    sys.exit(1)\n"
    ).format(
        module=module_map[engine],
        query=query,
        save_report=bool(save_report),
        engine=engine,
        contract_import=contract_import,
        contract_setup=contract_setup,
        research_call=research_call,
    )

    engine_command = _resolve_engine_command()
    proc = subprocess.Popen(
        engine_command + ["-c", script],
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        stdout, stderr = proc.communicate(timeout=int(timeout_sec))
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        raise

    out = stdout.decode("utf-8", "replace")
    err = stderr.decode("utf-8", "replace")
    result = {
        "engine": engine,
        "python_command": engine_command,
        "returncode": proc.returncode,
        "stdout_tail": out[-12000:],
        "stderr_tail": err[-12000:],
        "reports_after_run": list_reports(limit=10),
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


def start_engine(
    engine: str,
    query: str,
    save_report: bool = True,
    timeout_sec: int = DEFAULT_ASYNC_TIMEOUT_SEC,
    query_contract: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return start_engine_job(
        project_root=PROJECT_ROOT,
        report_dirs=REPORT_DIRS,
        engine_command=_resolve_engine_command(),
        engine=engine,
        query=query,
        save_report=save_report,
        timeout_sec=timeout_sec,
        query_contract_payload=query_contract,
    )


def run_engine(
    engine: str,
    query: str,
    save_report: bool = True,
    timeout_sec: int = DEFAULT_ASYNC_TIMEOUT_SEC,
    query_contract: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Backward-compatible async engine entrypoint.

    Historically this tool executed synchronously and often hit caller timeouts.
    It now behaves like start_engine: launch the job in the background and
    return a job_id immediately.
    """
    return start_engine(
        engine=engine,
        query=query,
        save_report=save_report,
        timeout_sec=timeout_sec,
        query_contract=query_contract,
    )


TOOLS = {
    "project_overview": {
        "description": "Inspect the BettaFish public-opinion analysis project structure and available engines.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": lambda args: project_overview(),
    },
    "list_files": {
        "description": "List project files and folders under a given directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "relative_dir": {"type": "string", "default": "."},
                "limit": {"type": "integer", "default": 200},
                "max_depth": {"type": "integer", "default": 3},
                "include_dirs": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
        "handler": lambda args: _list_paths(
            args.get("relative_dir", "."),
            args.get("limit", 200),
            args.get("max_depth", 3),
            args.get("include_dirs", False),
        ),
    },
    "read_file": {
        "description": "Read a text file under the project root.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "max_chars": {"type": "integer", "default": 12000},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "handler": lambda args: read_project_file(args["path"], args.get("max_chars", 12000)),
    },
    "list_reports": {
        "description": "List generated public-opinion analysis reports in the project.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 20}},
            "additionalProperties": False,
        },
        "handler": lambda args: list_reports(args.get("limit", 20)),
    },
    "read_report": {
        "description": "Read the latest report or a specific report file under the project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "latest": {"type": "boolean", "default": True},
                "max_chars": {"type": "integer", "default": 12000},
            },
            "additionalProperties": False,
        },
        "handler": lambda args: read_report(args.get("path"), args.get("latest", True), args.get("max_chars", 12000)),
    },
    "analyze_sentiment": {
        "description": "Run a lightweight local sentiment check on one or more texts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "texts": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                }
            },
            "required": ["texts"],
            "additionalProperties": False,
        },
        "handler": lambda args: analyze_sentiment(args.get("texts", [])),
    },
    "run_engine": {
        "description": "Start one BettaFish analysis engine asynchronously and return a job_id immediately. Use get_job_status and read_report to retrieve results.",
        "inputSchema": engine_tool_schema(DEFAULT_ASYNC_TIMEOUT_SEC),
        "handler": lambda args: run_engine(
            args.get("engine", "query"),
            args["query"],
            args.get("save_report", True),
            args.get("timeout_sec", DEFAULT_ASYNC_TIMEOUT_SEC),
            args.get("query_contract"),
        ),
    },
    "start_engine": {
        "description": "Alias of run_engine. Start one BettaFish analysis engine asynchronously and return a job_id immediately.",
        "inputSchema": engine_tool_schema(DEFAULT_ASYNC_TIMEOUT_SEC),
        "handler": lambda args: start_engine(
            args.get("engine", "query"),
            args["query"],
            args.get("save_report", True),
            args.get("timeout_sec", DEFAULT_ASYNC_TIMEOUT_SEC),
            args.get("query_contract"),
        ),
    },
    "get_job_status": {
        "description": "Get the status of an asynchronous BettaFish engine job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "include_logs": {"type": "boolean", "default": True},
                "log_chars": {"type": "integer", "default": 4000},
            },
            "required": ["job_id"],
            "additionalProperties": False,
        },
        "handler": lambda args: get_job_status(
            PROJECT_ROOT,
            args["job_id"],
            args.get("include_logs", True),
            args.get("log_chars", 4000),
        ),
    },
}
TOOLS.update(lazy_structured_crawl_tools(lambda: PROJECT_ROOT))


def _jsonrpc_error(message: str, request_id: Any = None, code: int = -32603) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _validate_protocol_version(headers: Dict[str, str], request_obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    header_version = headers.get("mcp-protocol-version")
    body_version = (
        request_obj.get("params", {}).get("protocolVersion")
        if isinstance(request_obj.get("params"), dict)
        else None
    )
    negotiated = header_version or body_version or DEFAULT_PROTOCOL_VERSION
    if header_version and body_version and header_version != body_version:
        return _jsonrpc_error("MCP protocol version header does not match request body", None, -32001)
    if not SUPPORTED_PROTOCOL_RE.match(str(negotiated)):
        return _jsonrpc_error("Invalid MCP protocol version", None, -32600)
    return None


def _validate_standard_headers(headers: Dict[str, str], request_obj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    expected_method = request_obj.get("method")
    header_method = headers.get("mcp-method")
    if header_method and expected_method and header_method != expected_method:
        return _jsonrpc_error("Mcp-Method header does not match JSON-RPC method", None, -32001)

    if expected_method in {"tools/call", "resources/read", "prompts/get"}:
        header_name = headers.get("mcp-name")
        params = request_obj.get("params") if isinstance(request_obj.get("params"), dict) else {}
        expected_name = params.get("name") or params.get("uri")
        if header_name and expected_name and header_name != str(expected_name):
            return _jsonrpc_error("Mcp-Name header does not match request body", None, -32001)
    return None


def handle_request(request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = request.get("method")
    request_id = request.get("id")

    if method == "initialize":
        protocol_version = request.get("params", {}).get("protocolVersion", DEFAULT_PROTOCOL_VERSION)
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": protocol_version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "bettafish-streamable-http", "version": "0.2.0"},
            },
        }

    if method == "tools/list":
        tools = []
        for name in sorted(TOOLS):
            meta = TOOLS[name]
            tools.append(
                {
                    "name": name,
                    "description": meta["description"],
                    "inputSchema": meta["inputSchema"],
                }
            )
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}}

    if method == "tools/call":
        params = request.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in TOOLS:
            result = _error_text("Unknown tool: %s" % name)
        else:
            try:
                result = _tool_response(TOOLS[name]["handler"](args))
            except subprocess.TimeoutExpired:
                result = _error_text("Tool timed out. Increase timeout_sec or run a smaller task.")
            except StructuredCrawlError as exc:
                result = _error_text(f"{exc.code}: {exc}")
            except Exception as exc:
                if DEBUG:
                    result = _error_text("%s\n%s" % (exc, traceback.format_exc()))
                else:
                    result = _error_text(str(exc))
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    if method and method.startswith("notifications/"):
        return None

    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32601, "message": "Method not found: %s" % method},
    }


def run_stdio() -> None:
    os.chdir(str(PROJECT_ROOT))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("stdio transport expects one JSON-RPC object per line")
            response = handle_request(request)
        except Exception as exc:
            response = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32603, "message": str(exc) if not DEBUG else "%s\n%s" % (exc, traceback.format_exc())},
            }
        if response is not None:
            sys.stdout.write(_json_dump(response) + "\n")
            sys.stdout.flush()


def _parse_allowed_origins(values: Optional[Iterable[str]]) -> List[str]:
    origins: List[str] = []
    if not values:
        return origins
    for item in values:
        if not item:
            continue
        origins.extend([part.strip() for part in str(item).split(",") if part.strip()])
    return origins


def _origin_allowed(origin: Optional[str], allowed_origins: List[str]) -> bool:
    if not origin:
        return True

    if origin == "null":
        return False

    if allowed_origins:
        return origin in allowed_origins

    return origin.startswith("http://localhost") or origin.startswith("https://localhost") or origin.startswith("http://127.0.0.1") or origin.startswith("https://127.0.0.1")


def _auth_allowed(headers: Dict[str, str], token: str) -> bool:
    if not token:
        return True
    auth = headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return False
    provided = auth.split(" ", 1)[1].strip()
    return hmac.compare_digest(provided, token)


def _json_body(status_code: int, body: Dict[str, Any], extra_headers: Optional[Dict[str, str]] = None):
    payload = _json_dump(body).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(payload)),
    }
    if extra_headers:
        headers.update(extra_headers)
    return status_code, headers, payload


def _empty_body(status_code: int, extra_headers: Optional[Dict[str, str]] = None):
    headers = {"Content-Length": "0"}
    if extra_headers:
        headers.update(extra_headers)
    return status_code, headers, b""


def process_http_request(
    method: str,
    path: str,
    headers: Dict[str, str],
    raw_body: bytes,
    token: str,
    allowed_origins: List[str],
):
    normalized_headers = {key.lower(): value for key, value in headers.items()}
    parsed = urlparse(path)

    origin = normalized_headers.get("origin")
    if parsed.path in {"/mcp", "/health"} and not _origin_allowed(origin, allowed_origins):
        return _json_body(403, {"error": "Forbidden origin"})

    if parsed.path in {"/mcp"} and not _auth_allowed(normalized_headers, token):
        return _json_body(401, {"error": "Unauthorized"}, {"WWW-Authenticate": "Bearer"})

    if parsed.path == "/health":
        if method != "GET":
            return _empty_body(405, {"Allow": "GET"})
        return _json_body(200, {"status": "ok", "project_root": str(PROJECT_ROOT)})

    if parsed.path != "/mcp":
        return _json_body(404, {"error": "Not found"})

    if method == "GET":
        return _empty_body(405, {"Allow": "POST"})
    if method != "POST":
        return _empty_body(405, {"Allow": "GET, POST"})

    try:
        body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception:
        return _json_body(400, _jsonrpc_error("Invalid JSON body", None, -32600))

    if isinstance(body, list):
        return _json_body(400, _jsonrpc_error("JSON-RPC batch is not supported over HTTP for this server", None, -32600))
    if not isinstance(body, dict):
        return _json_body(400, _jsonrpc_error("Request body must be a JSON object", None, -32600))

    version_error = _validate_protocol_version(normalized_headers, body)
    if version_error:
        return _json_body(400, version_error)
    header_error = _validate_standard_headers(normalized_headers, body)
    if header_error:
        return _json_body(400, header_error)

    if "method" not in body:
        return _empty_body(202)

    response_obj = handle_request(body)
    if response_obj is None:
        return _empty_body(202)

    accept = normalized_headers.get("accept", "")
    if "text/event-stream" in accept.lower():
        payload = ("data: " + _json_dump(response_obj) + "\n\n").encode("utf-8")
        return (
            200,
            {
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Content-Length": str(len(payload)),
            },
            payload,
        )

    return _json_body(200, response_obj)


def make_http_handler(token: str, allowed_origins: List[str]):
    class MCPHandler(BaseHTTPRequestHandler):
        server_version = "BettaFishMCP/0.2.0"

        def _dispatch(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length else b""
            status_code, response_headers, payload = process_http_request(
                method=self.command,
                path=self.path,
                headers=dict(self.headers.items()),
                raw_body=raw_body,
                token=token,
                allowed_origins=allowed_origins,
            )
            self.send_response(status_code)
            for key, value in response_headers.items():
                self.send_header(key, value)
            self.end_headers()
            if payload:
                self.wfile.write(payload)
                self.wfile.flush()

        def do_GET(self):
            self._dispatch()

        def do_POST(self):
            self._dispatch()

        def log_message(self, format: str, *args):
            sys.stderr.write("%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), format % args))

    return MCPHandler


def run_http_server(host: str, port: int, token: str, allowed_origins: List[str]) -> None:
    handler = make_http_handler(token=token, allowed_origins=allowed_origins)
    with ThreadingHTTPServer((host, port), handler) as server:
        sys.stderr.write("BettaFish MCP HTTP server listening on http://%s:%s\n" % (host, port))
        sys.stderr.flush()
        server.serve_forever()


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="BettaFish MCP server")
    parser.add_argument("--transport", choices=["stdio", "http"], default=os.environ.get("BETTAFISH_MCP_TRANSPORT", "stdio"))
    parser.add_argument("--project-root", default=os.environ.get("BETTAFISH_PROJECT_ROOT"))
    parser.add_argument("--host", default=os.environ.get("BETTAFISH_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("BETTAFISH_MCP_PORT", "8787")))
    parser.add_argument("--token", default=os.environ.get("BETTAFISH_MCP_TOKEN", ""))
    parser.add_argument("--allowed-origin", action="append", default=None, help="Repeatable; comma-separated origins are also accepted.")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> None:
    _wrap_stdio()
    args = parse_args(argv)
    configure_project_root(args.project_root)
    os.chdir(str(PROJECT_ROOT))

    allowed_origins = _parse_allowed_origins(args.allowed_origin)
    env_allowed = os.environ.get("BETTAFISH_MCP_ALLOWED_ORIGINS", "")
    if env_allowed:
        allowed_origins.extend([item.strip() for item in env_allowed.split(",") if item.strip()])

    if args.transport == "http":
        run_http_server(args.host, args.port, args.token, allowed_origins)
    else:
        run_stdio()


if __name__ == "__main__":
    main()
