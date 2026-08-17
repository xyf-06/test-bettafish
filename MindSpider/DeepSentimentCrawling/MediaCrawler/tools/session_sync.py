"""Synchronize browser session state without exposing sensitive values."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SessionSyncSummary:
    cookie_names: tuple[str, ...]
    local_storage_keys: tuple[str, ...]


async def sync_client_session(client, browser_context, page) -> SessionSyncSummary:
    cookies = await browser_context.cookies()
    cookie_dict = {
        str(item.get("name") or ""): str(item.get("value") or "")
        for item in cookies
        if str(item.get("name") or "")
    }
    cookie_string = "; ".join(f"{name}={value}" for name, value in cookie_dict.items())
    local_storage = dict(await page.evaluate("() => window.localStorage") or {})

    headers = getattr(client, "headers", None)
    if isinstance(headers, dict):
        headers["Cookie"] = cookie_string
    default_headers = getattr(client, "default_headers", None)
    if isinstance(default_headers, dict):
        default_headers["cookie"] = cookie_string
    client.cookie_dict = cookie_dict
    client.local_storage = local_storage

    return SessionSyncSummary(
        cookie_names=tuple(sorted(cookie_dict)),
        local_storage_keys=tuple(sorted(str(key) for key in local_storage)),
    )
