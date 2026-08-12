"""Validation and JSON schemas for structured crawl MCP requests."""

from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping, Tuple

from InsightEngine.utils.query_contract import QueryContract

from .error_codes import INVALID_QUERY_CONTRACT, InvalidCrawlRequest


ALLOWED_PLATFORMS = ("wb", "zhihu", "bili", "xhs", "dy")
MAX_PLATFORMS = 5
MAX_ALIASES = 10
MAX_FACETS = 12
MAX_KEYWORDS = 20
MAX_NOTES_PER_PLATFORM = 500
MAX_TIMEOUT_SEC = 3600
_START_FIELDS = frozenset(
    {"query_contract", "keywords", "max_notes_per_platform", "timeout_sec", "notes"}
)
_CONTRACT_FIELDS = frozenset(
    {
        "original_query",
        "topic",
        "topic_aliases",
        "facets",
        "platforms",
        "date_range",
        "contract_version",
        "contract_id",
    }
)


def _invalid(message: str) -> InvalidCrawlRequest:
    return InvalidCrawlRequest(INVALID_QUERY_CONTRACT, message)


def _bounded_strings(
    value: Any,
    *,
    field: str,
    maximum: int,
    required: bool = False,
) -> Tuple[str, ...]:
    if value is None:
        value = ()
    if not isinstance(value, (list, tuple)):
        raise _invalid(f"{field} must be an array")
    items = tuple(str(item).strip() for item in value if str(item).strip())
    if required and not items:
        raise _invalid(f"{field} must not be empty")
    if len(items) > maximum:
        raise _invalid(f"{field} exceeds the limit of {maximum}")
    return items


def parse_start_crawl_request(arguments: Mapping[str, Any]) -> Tuple[QueryContract, Dict[str, Any]]:
    if not isinstance(arguments, Mapping):
        raise _invalid("start_crawl arguments must be an object")
    unknown_arguments = sorted(set(arguments) - _START_FIELDS)
    if unknown_arguments:
        raise _invalid(f"Unsupported start_crawl fields: {unknown_arguments}")
    raw_contract = arguments.get("query_contract")
    if not isinstance(raw_contract, Mapping):
        raise _invalid("query_contract is required")
    unknown_contract_fields = sorted(set(raw_contract) - _CONTRACT_FIELDS)
    if unknown_contract_fields:
        raise _invalid(f"Unsupported query_contract fields: {unknown_contract_fields}")

    topic = str(raw_contract.get("topic") or "").strip()
    if not topic:
        raise _invalid("query_contract.topic is required")
    aliases = _bounded_strings(
        raw_contract.get("topic_aliases"), field="topic_aliases", maximum=MAX_ALIASES
    )
    facets = _bounded_strings(raw_contract.get("facets"), field="facets", maximum=MAX_FACETS)
    platforms = _bounded_strings(
        raw_contract.get("platforms"),
        field="platforms",
        maximum=MAX_PLATFORMS,
        required=True,
    )
    unknown = sorted(set(platforms) - set(ALLOWED_PLATFORMS))
    if unknown:
        raise _invalid(f"Unsupported platforms: {unknown}")

    try:
        contract_version = int(raw_contract.get("contract_version", 1))
    except (TypeError, ValueError) as exc:
        raise _invalid("contract_version must be an integer") from exc
    date_range = raw_contract.get("date_range") or {}
    if not isinstance(date_range, Mapping):
        raise _invalid("date_range must be an object")
    contract = QueryContract.from_components(
        original_query=str(raw_contract.get("original_query") or ""),
        topic=topic,
        topic_aliases=aliases,
        facets=facets,
        platforms=platforms,
        date_range=date_range,
        contract_version=contract_version,
    )
    supplied_contract_id = raw_contract.get("contract_id")
    if supplied_contract_id and str(supplied_contract_id) != contract.contract_id:
        raise _invalid("query_contract.contract_id does not match its semantic fields")

    keywords = _bounded_strings(
        arguments.get("keywords"), field="keywords", maximum=MAX_KEYWORDS
    )
    max_notes = _bounded_integer(
        arguments.get("max_notes_per_platform", 100),
        field="max_notes_per_platform",
        minimum=1,
        maximum=MAX_NOTES_PER_PLATFORM,
    )
    timeout_sec = _bounded_integer(
        arguments.get("timeout_sec", 900),
        field="timeout_sec",
        minimum=1,
        maximum=MAX_TIMEOUT_SEC,
    )
    notes = str(arguments.get("notes") or "").strip()
    if len(notes) > 1000:
        raise _invalid("notes exceeds the limit of 1000 characters")
    return contract, {
        "keywords": keywords,
        "max_notes_per_platform": max_notes,
        "timeout_sec": timeout_sec,
        "notes": notes,
    }


def validate_platform(value: Any) -> str:
    platform = str(value or "").strip()
    if platform not in ALLOWED_PLATFORMS:
        raise _invalid(f"Unsupported platform: {platform}")
    return platform


def require_crawl_id(arguments: Mapping[str, Any]) -> str:
    crawl_id = str((arguments or {}).get("crawl_id") or "").strip()
    if not crawl_id:
        raise _invalid("crawl_id is required")
    return crawl_id


def _bounded_integer(value: Any, *, field: str, minimum: int, maximum: int) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise _invalid(f"{field} must be an integer") from exc
    if not minimum <= result <= maximum:
        raise _invalid(f"{field} must be between {minimum} and {maximum}")
    return result


def structured_tool_schemas() -> Dict[str, Dict[str, Any]]:
    string_array = lambda maximum: {
        "type": "array",
        "items": {"type": "string", "minLength": 1},
        "maxItems": maximum,
        "uniqueItems": True,
    }
    platform = {"type": "string", "enum": list(ALLOWED_PLATFORMS)}
    crawl_id = {"type": "string", "minLength": 1}
    query_contract = {
        "type": "object",
        "properties": {
            "original_query": {"type": "string"},
            "topic": {"type": "string", "minLength": 1},
            "topic_aliases": string_array(MAX_ALIASES),
            "facets": string_array(MAX_FACETS),
            "platforms": {
                "type": "array",
                "items": platform,
                "minItems": 1,
                "maxItems": MAX_PLATFORMS,
                "uniqueItems": True,
            },
            "date_range": {"type": "object"},
            "contract_version": {"type": "integer", "const": 1},
            "contract_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        },
        "required": ["topic", "platforms"],
        "additionalProperties": False,
    }
    return {
        "start_crawl": {
            "type": "object",
            "properties": {
                "query_contract": query_contract,
                "keywords": string_array(MAX_KEYWORDS),
                "max_notes_per_platform": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_NOTES_PER_PLATFORM,
                    "default": 100,
                },
                "timeout_sec": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_TIMEOUT_SEC,
                    "default": 900,
                },
                "notes": {"type": "string", "maxLength": 1000},
            },
            "required": ["query_contract"],
            "additionalProperties": False,
        },
        "get_crawl_status": {
            "type": "object",
            "properties": {"crawl_id": crawl_id},
            "required": ["crawl_id"],
            "additionalProperties": False,
        },
        "check_platform_login": {
            "type": "object",
            "properties": {"platform": platform},
            "required": ["platform"],
            "additionalProperties": False,
        },
        "query_crawl_evidence": {
            "type": "object",
            "properties": {
                "crawl_id": crawl_id,
                "platform": platform,
                "accepted": {"type": "boolean"},
                "content_type": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "required": ["crawl_id"],
            "additionalProperties": False,
        },
        "cancel_job": {
            "type": "object",
            "properties": {"crawl_id": crawl_id},
            "required": ["crawl_id"],
            "additionalProperties": False,
        },
    }
