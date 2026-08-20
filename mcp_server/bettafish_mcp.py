#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Local MCP server for the BettaFish public-opinion analysis project.

This implementation intentionally avoids the external MCP Python SDK so it can
run on locked-down machines without downloading new packages.
"""

from __future__ import print_function

import glob
import io
import json
import os
import shutil
import subprocess
import sys
import traceback
from datetime import datetime

try:
    from bettafish_async_jobs import (
        DEFAULT_ASYNC_TIMEOUT_SEC,
        _build_engine_script,
        _query_contract_payload,
        _validate_engine_contract,
        execute_engine_sync,
        get_job_status,
        start_engine_job,
    )
except ImportError:
    from mcp_server.bettafish_async_jobs import (
        DEFAULT_ASYNC_TIMEOUT_SEC,
        _build_engine_script,
        _query_contract_payload,
        _validate_engine_contract,
        execute_engine_sync,
        get_job_status,
        start_engine_job,
    )

from mcp_server.tool_registry import lazy_structured_crawl_tools
from mcp_server.error_codes import StructuredCrawlError
from mcp_server.crawl_contracts import engine_tool_schema

try:
    from pathlib import Path
except ImportError:  # pragma: no cover - Python 3.4 fallback
    Path = None


PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
REPORT_DIRS = [
    "reports",
    "final_reports",
    "query_engine_streamlit_reports",
    "media_engine_streamlit_reports",
    "insight_engine_streamlit_reports",
]

POSITIVE_WORDS = set([
    "支持", "认可", "喜欢", "满意", "优秀", "利好", "增长", "提升", "改善", "成功",
    "positive", "good", "great", "excellent", "support", "like", "satisfied",
])
NEGATIVE_WORDS = set([
    "反对", "质疑", "失望", "不满", "差评", "风险", "危机", "下滑", "投诉", "失败",
    "negative", "bad", "poor", "risk", "crisis", "complaint", "fail",
])


def _wrap_stdio():
    if hasattr(sys.stdin, "buffer"):
        sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", newline="\n")


def _safe_join(relative_path):
    target = os.path.abspath(os.path.join(PROJECT_ROOT, relative_path))
    if not (target == PROJECT_ROOT or target.startswith(PROJECT_ROOT + os.sep)):
        raise ValueError("Path is outside project root")
    return target


def _python_in_prefix(prefix):
    if os.name == "nt":
        return os.path.join(str(prefix), "python.exe")
    return os.path.join(str(prefix), "bin", "python")


def _conda_base_from_python(python_path):
    if not python_path:
        return None
    normalized = os.path.abspath(os.path.expanduser(str(python_path)))
    env_or_root = os.path.dirname(normalized)
    if os.path.basename(env_or_root).lower() in ["scripts", "bin"]:
        env_or_root = os.path.dirname(env_or_root)
    if os.path.basename(os.path.dirname(env_or_root)).lower() == "envs":
        return os.path.dirname(os.path.dirname(env_or_root))
    return env_or_root


def _conda_base_from_executable(conda_exe):
    if not conda_exe:
        return None
    normalized = os.path.abspath(os.path.expanduser(str(conda_exe)))
    exe_dir = os.path.dirname(normalized)
    if os.path.basename(exe_dir).lower() in ["scripts", "condabin", "bin"]:
        return os.path.dirname(exe_dir)
    return exe_dir


def _iter_conda_base_candidates():
    seen = set()

    def _push(path):
        if not path:
            return
        normalized = os.path.abspath(os.path.expanduser(str(path)))
        if normalized in seen:
            return
        seen.add(normalized)
        yield normalized

    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        for candidate in _push(_conda_base_from_python(_python_in_prefix(conda_prefix))):
            yield candidate

    conda_exe = os.environ.get("CONDA_EXE")
    if conda_exe:
        for candidate in _push(_conda_base_from_executable(conda_exe)):
            yield candidate

    for candidate in _push(_conda_base_from_python(sys.executable)):
        yield candidate

    for root_name in ["anaconda3", "miniconda3", "mambaforge", "miniforge3", "micromamba"]:
        for candidate in _push(os.path.join(os.path.expanduser("~"), root_name)):
            yield candidate


def _iter_conda_executable_candidates():
    seen = set()

    def _push(path):
        if not path:
            return
        normalized = os.path.abspath(os.path.expanduser(str(path)))
        if normalized in seen:
            return
        seen.add(normalized)
        yield normalized

    conda_exe = os.environ.get("CONDA_EXE") or shutil.which("conda")
    if conda_exe:
        for candidate in _push(conda_exe):
            yield candidate

    for base in _iter_conda_base_candidates():
        if os.name == "nt":
            for suffix in [os.path.join("Scripts", "conda.exe"), os.path.join("condabin", "conda.bat")]:
                for candidate in _push(os.path.join(base, suffix)):
                    yield candidate
        else:
            for candidate in _push(os.path.join(base, "bin", "conda")):
                yield candidate


def _iter_engine_python_candidates():
    override = os.environ.get("BETTAFISH_ENGINE_PYTHON")
    if override:
        yield os.path.expanduser(override)

    env_name = os.environ.get("BETTAFISH_CONDA_ENV", "bettafish")
    for name in [env_name, "bettafish"]:
        if not name:
            continue
        for base in _iter_conda_base_candidates():
            yield _python_in_prefix(os.path.join(base, "envs", name))

    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        yield _python_in_prefix(conda_prefix)

    if os.name == "nt":
        yield os.path.join(PROJECT_ROOT, ".venv", "Scripts", "python.exe")
        yield os.path.join(PROJECT_ROOT, "venv", "Scripts", "python.exe")
    else:
        yield os.path.join(PROJECT_ROOT, ".venv", "bin", "python")
        yield os.path.join(PROJECT_ROOT, "venv", "bin", "python")


def _resolve_engine_command():
    for candidate in _iter_engine_python_candidates():
        candidate = os.path.abspath(os.path.expanduser(candidate))
        if os.path.isfile(candidate):
            return [candidate]

    conda_env = os.environ.get("BETTAFISH_CONDA_ENV", "bettafish")
    if conda_env:
        for conda_exe in _iter_conda_executable_candidates():
            if os.path.isfile(conda_exe):
                return [conda_exe, "run", "-n", conda_env, "python"]

    return [sys.executable]


def _json_dump(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _result_text(data):
    if isinstance(data, (dict, list)):
        text = json.dumps(data, ensure_ascii=False, indent=2)
    else:
        text = str(data)
    return {"content": [{"type": "text", "text": text}]}


def _error_text(message):
    return {"content": [{"type": "text", "text": str(message)}], "isError": True}


def project_overview():
    files = []
    for root, dirnames, filenames in os.walk(PROJECT_ROOT):
        if ".git" in dirnames:
            dirnames.remove(".git")
        rel_root = os.path.relpath(root, PROJECT_ROOT)
        depth = 0 if rel_root == "." else rel_root.count(os.sep) + 1
        if depth > 2:
            dirnames[:] = []
            continue
        for name in filenames:
            rel = name if rel_root == "." else os.path.join(rel_root, name)
            files.append(rel.replace("\\", "/"))

    engines = {
        "query": os.path.exists(_safe_join("QueryEngine/agent.py")),
        "media": os.path.exists(_safe_join("MediaEngine/agent.py")),
        "insight": os.path.exists(_safe_join("InsightEngine/agent.py")),
        "report": os.path.exists(_safe_join("ReportEngine/agent.py")),
        "mindspider": os.path.exists(_safe_join("MindSpider/main.py")),
    }
    return {
        "project_root": PROJECT_ROOT,
        "engines": engines,
        "report_dirs": REPORT_DIRS,
        "top_level_files_sample": files[:120],
    }


def list_reports(limit=20):
    rows = []
    for directory in REPORT_DIRS:
        abs_dir = _safe_join(directory)
        if not os.path.isdir(abs_dir):
            continue
        patterns = ["*.md", "*.html", "*.json", "*.txt"]
        for pattern in patterns:
            for path in glob.glob(os.path.join(abs_dir, pattern)):
                stat = os.stat(path)
                rows.append({
                    "path": os.path.relpath(path, PROJECT_ROOT).replace("\\", "/"),
                    "size_bytes": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                })
    rows.sort(key=lambda item: item["modified"], reverse=True)
    return rows[:int(limit)]


def read_report(path=None, latest=True, max_chars=12000):
    reports = list_reports(limit=200)
    if latest or not path:
        if not reports:
            return {"message": "No report files found.", "reports": []}
        path = reports[0]["path"]

    abs_path = _safe_join(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(path)
    with io.open(abs_path, "r", encoding="utf-8", errors="replace") as handle:
        content = handle.read(int(max_chars))
    return {
        "path": path,
        "truncated_to_chars": int(max_chars),
        "content": content,
    }


def analyze_sentiment(texts):
    if isinstance(texts, str):
        texts = [texts]
    results = []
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
        results.append({
            "text": raw,
            "label": label,
            "confidence": round(confidence, 3),
            "positive_hits": pos,
            "negative_hits": neg,
            "note": "Lightweight lexicon result; use project model tools after dependencies are installed for model-based prediction.",
        })
    return results


def run_engine_sync(engine, query, save_report=True, timeout_sec=900, query_contract=None):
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
        f"    result=agent.research({query!r}, query_contract=query_contract, save_report={bool(save_report)})\n"
        if engine == "insight"
        else f"    result=agent.research({query!r}, save_report={bool(save_report)})\n"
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
        "    agent=DeepSearchAgent()\n"
        "{contract_setup}"
        "{research_call}"
        "    print(json.dumps({{'ok':True,'engine':{engine!r},'result':result}}, ensure_ascii=False, default=str))\n"
        "except Exception as exc:\n"
        "    payload={{\n"
        "        'ok':False,\n"
        "        'engine':{engine!r},\n"
        "        'error_type':type(exc).__name__,\n"
        "        'error_module':type(exc).__module__,\n"
        "        'message':str(exc),\n"
        "        'repr':repr(exc),\n"
        "        'request_url':str(getattr(getattr(exc, 'request', None), 'url', '')),\n"
        "        'cause_type':type(exc.__cause__).__name__ if exc.__cause__ else '',\n"
        "        'cause_module':type(exc.__cause__).__module__ if exc.__cause__ else '',\n"
        "        'cause_message':str(exc.__cause__) if exc.__cause__ else '',\n"
        "        'traceback':traceback.format_exc(),\n"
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
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout, stderr = proc.communicate(timeout=int(timeout_sec))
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
    engine,
    query,
    save_report=True,
    timeout_sec=DEFAULT_ASYNC_TIMEOUT_SEC,
    query_contract=None,
):
    return start_engine_job(
        project_root=Path(PROJECT_ROOT) if Path is not None else Path(PROJECT_ROOT),
        report_dirs=REPORT_DIRS,
        engine_command=_resolve_engine_command(),
        engine=engine,
        query=query,
        save_report=save_report,
        timeout_sec=timeout_sec,
        query_contract_payload=query_contract,
    )


def run_engine(
    engine,
    query,
    save_report=True,
    timeout_sec=DEFAULT_ASYNC_TIMEOUT_SEC,
    query_contract=None,
):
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
            Path(PROJECT_ROOT) if Path is not None else Path(PROJECT_ROOT),
            args["job_id"],
            args.get("include_logs", True),
            args.get("log_chars", 4000),
        ),
    },
}
TOOLS.update(lazy_structured_crawl_tools(lambda: PROJECT_ROOT))


def handle_request(request):
    method = request.get("method")
    request_id = request.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": request.get("params", {}).get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "bettafish-public-opinion", "version": "0.1.0"},
            },
        }

    if method == "tools/list":
        tools = []
        for name, meta in TOOLS.items():
            tools.append({
                "name": name,
                "description": meta["description"],
                "inputSchema": meta["inputSchema"],
            })
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}}

    if method == "tools/call":
        params = request.get("params", {})
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in TOOLS:
            result = _error_text("Unknown tool: %s" % name)
        else:
            try:
                result = _result_text(TOOLS[name]["handler"](args))
            except subprocess.TimeoutExpired:
                result = _error_text("Tool timed out. Increase timeout_sec or run a smaller task.")
            except StructuredCrawlError as exc:
                result = _error_text("%s: %s" % (exc.code, exc))
            except Exception as exc:
                result = _error_text("%s\n%s" % (exc, traceback.format_exc()))
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    if method and method.startswith("notifications/"):
        return None

    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32601, "message": "Method not found: %s" % method},
    }


def main():
    _wrap_stdio()
    os.chdir(PROJECT_ROOT)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            response = handle_request(json.loads(line))
        except Exception as exc:
            response = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32603, "message": "%s" % exc},
            }
        if response is not None:
            sys.stdout.write(_json_dump(response) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
