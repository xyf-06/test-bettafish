"""Normalize platform login checks into explicit, non-destructive outcomes."""

from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable


class LoginStatus(str, Enum):
    AUTHENTICATED = "authenticated"
    UNAUTHENTICATED = "unauthenticated"
    PROBE_ERROR = "probe_error"


@dataclass(frozen=True)
class LoginProbeResult:
    platform: str
    status: LoginStatus
    reason: str = ""


async def probe_login_state(
    platform: str,
    check: Callable[[], Awaitable[bool]],
) -> LoginProbeResult:
    """Run a platform login check without treating a probe failure as logout."""
    try:
        status = LoginStatus.AUTHENTICATED if await check() else LoginStatus.UNAUTHENTICATED
        return LoginProbeResult(platform=platform, status=status)
    except Exception as exc:
        return LoginProbeResult(
            platform=platform,
            status=LoginStatus.PROBE_ERROR,
            reason=f"{type(exc).__name__}: {exc}",
        )
