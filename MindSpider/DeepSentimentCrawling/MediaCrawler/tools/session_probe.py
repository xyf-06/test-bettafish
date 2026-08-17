"""Normalize platform login checks into explicit, non-destructive outcomes."""

from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable


class LoginStatus(str, Enum):
    AUTHENTICATED = "authenticated"
    UNAUTHENTICATED = "unauthenticated"
    INDETERMINATE = "indeterminate"
    PROBE_ERROR = "probe_error"
    VERIFICATION_REQUIRED = "verification_required"


@dataclass(frozen=True)
class LoginProbeResult:
    platform: str
    status: LoginStatus
    reason: str = ""


@dataclass(frozen=True)
class LoginDecision:
    action: str
    error: str = ""


async def probe_login_state(
    platform: str,
    check: Callable[[], Awaitable[bool]],
) -> LoginProbeResult:
    """Run a platform login check without treating a probe failure as logout."""
    try:
        status = LoginStatus.AUTHENTICATED if await check() else LoginStatus.UNAUTHENTICATED
        return LoginProbeResult(platform=platform, status=status)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        if "verification required" in reason.casefold() or "验证码" in reason:
            return LoginProbeResult(
                platform=platform,
                status=LoginStatus.VERIFICATION_REQUIRED,
                reason=reason,
            )
        return LoginProbeResult(
            platform=platform,
            status=LoginStatus.PROBE_ERROR,
            reason=reason,
        )


async def probe_combined_login_state(
    platform: str,
    page,
    login_selectors,
    api_probe: Callable[[], Awaitable[bool]],
) -> LoginProbeResult:
    """Combine page and API signals without treating an empty API result as logout."""
    try:
        body_visible = bool(await page.locator("body").is_visible())
        login_visible = any(
            [await page.locator(selector).is_visible() for selector in login_selectors]
        )
    except Exception as exc:
        body_visible = False
        login_visible = False
        page_reason = f"{type(exc).__name__}: {exc}"
    else:
        page_reason = ""

    if body_visible and login_visible:
        return LoginProbeResult(platform, LoginStatus.UNAUTHENTICATED, "login_control_visible")

    try:
        api_result = await api_probe()
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        if "verification required" in reason.casefold() or "验证码" in reason:
            return LoginProbeResult(platform, LoginStatus.VERIFICATION_REQUIRED, reason)
        return LoginProbeResult(
            platform,
            LoginStatus.INDETERMINATE,
            reason if body_visible else "; ".join(value for value in (page_reason, reason) if value),
        )

    if api_result is True:
        return LoginProbeResult(platform, LoginStatus.AUTHENTICATED)
    return LoginProbeResult(platform, LoginStatus.INDETERMINATE, "api_probe_empty")


def choose_login_action(
    probe: LoginProbeResult,
    interactive_allowed: bool,
) -> LoginDecision:
    """Choose whether a verified session may continue or needs visible login."""
    if probe.status is LoginStatus.AUTHENTICATED:
        return LoginDecision("continue")
    if probe.status is LoginStatus.UNAUTHENTICATED and interactive_allowed:
        return LoginDecision("interactive_login")
    if probe.status is LoginStatus.UNAUTHENTICATED:
        return LoginDecision(
            "fail",
            "No authenticated session and interactive login is disabled.",
        )
    if probe.status is LoginStatus.VERIFICATION_REQUIRED:
        if interactive_allowed:
            return LoginDecision("interactive_verification")
        return LoginDecision("fail", f"Platform verification required: {probe.reason}")
    if probe.status is LoginStatus.INDETERMINATE:
        return LoginDecision("fail", f"Login state is indeterminate: {probe.reason}")
    return LoginDecision("fail", f"Login-state probe failed: {probe.reason}")
