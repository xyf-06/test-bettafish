"""Shared structured crawl tool registry for every MCP transport."""

from __future__ import annotations

from pathlib import Path
from threading import Lock
from typing import Any, Callable, Dict

from .crawl_contracts import (
    parse_start_crawl_request,
    require_crawl_id,
    structured_tool_schemas,
    validate_platform,
)
from .crawl_service import default_crawl_service


STRUCTURED_CRAWL_TOOL_NAMES = {
    "start_crawl",
    "get_crawl_status",
    "check_platform_login",
    "query_crawl_evidence",
    "cancel_job",
}

_DESCRIPTIONS = {
    "start_crawl": "Create a durable crawl job from a structured QueryContract.",
    "get_crawl_status": "Read the current durable crawl and per-platform status without mutation.",
    "check_platform_login": "Probe one platform and return authenticated, unauthenticated, or indeterminate.",
    "query_crawl_evidence": "Read evidence belonging to one explicit crawl_id; never falls back to history.",
    "cancel_job": "Request cancellation of one crawl job. Repeated requests are idempotent.",
}


def build_structured_crawl_tools(service_provider: Callable[[], Any]) -> Dict[str, Dict[str, Any]]:
    schemas = structured_tool_schemas()
    tools = {}
    for name in sorted(STRUCTURED_CRAWL_TOOL_NAMES):
        tools[name] = {
            "description": _DESCRIPTIONS[name],
            "inputSchema": schemas[name],
            "handler": _handler(service_provider, name),
        }
    return tools


def _handler(service_provider: Callable[[], Any], name: str) -> Callable[[Dict[str, Any]], Any]:
    def call(arguments):
        validated_arguments = arguments or {}
        _validate_before_service_initialization(name, validated_arguments)
        return getattr(service_provider(), name)(validated_arguments)

    return call


def _validate_before_service_initialization(name: str, arguments: Dict[str, Any]) -> None:
    if name == "start_crawl":
        parse_start_crawl_request(arguments)
    elif name == "check_platform_login":
        validate_platform(arguments.get("platform"))
    elif name in {"get_crawl_status", "query_crawl_evidence", "cancel_job"}:
        require_crawl_id(arguments)


def lazy_structured_crawl_tools(project_root_provider: Callable[[], Any]) -> Dict[str, Dict[str, Any]]:
    service = None
    lock = Lock()

    def provide_service():
        nonlocal service
        if service is None:
            with lock:
                if service is None:
                    service = default_crawl_service(Path(project_root_provider()))
        return service

    return build_structured_crawl_tools(provide_service)
