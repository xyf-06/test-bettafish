"""Redacted response shape diagnostics and bounded API/browser classification."""

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Sequence


_BROWSER_CROSS_CHECK_LIMIT = asyncio.Semaphore(1)


@dataclass(frozen=True)
class CrossCheckResult:
    response_class: str
    api_count: int
    browser_count: int


class PlatformResponseError(RuntimeError):
    def __init__(self, response_class: str):
        self.response_class = str(response_class)
        super().__init__(self.response_class)


def summarize_response(http_status: int, payload: Any) -> dict:
    if isinstance(payload, Mapping):
        top_level_keys = sorted(str(key) for key in payload)
        field_types = {
            str(key): type(value).__name__
            for key, value in sorted(payload.items(), key=lambda item: str(item[0]))
        }
        collection_counts = {
            str(key): len(value)
            for key, value in payload.items()
            if isinstance(value, (list, tuple, set))
        }
    else:
        top_level_keys = []
        field_types = {"root": type(payload).__name__}
        collection_counts = {}
    return {
        "http_status": int(http_status),
        "top_level_keys": top_level_keys,
        "field_types": field_types,
        "collection_counts": collection_counts,
    }


def classify_api_browser_results(
    api_items: Sequence[Any] | None,
    browser_items: Sequence[Any] | None,
) -> CrossCheckResult:
    api_count = len(api_items or ())
    browser_count = len(browser_items or ())
    if api_count == 0 and browser_count == 0:
        response_class = "PLATFORM_BUSINESS_EMPTY"
    elif api_count == 0 and browser_count > 0:
        response_class = "PLATFORM_API_SOFT_BLOCK"
    elif api_count > 0 and browser_count == 0:
        response_class = "PLATFORM_SCHEMA_CHANGED"
    else:
        response_class = "success"
    return CrossCheckResult(response_class, api_count, browser_count)


async def run_bounded_browser_cross_check(
    api_items: Sequence[Any] | None,
    browser_probe: Callable[[], Awaitable[Sequence[Any] | None]],
    *,
    timeout_sec: float = 10.0,
) -> CrossCheckResult:
    async def _run() -> CrossCheckResult:
        async with _BROWSER_CROSS_CHECK_LIMIT:
            browser_items = await browser_probe()
        return classify_api_browser_results(api_items, browser_items)

    try:
        return await asyncio.wait_for(_run(), timeout=max(0.001, float(timeout_sec)))
    except (asyncio.TimeoutError, Exception):
        return CrossCheckResult("PLATFORM_NETWORK_ERROR", len(api_items or ()), 0)
