"""Explicit login and fetch outcomes shared by structured crawl layers."""

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional, Tuple


class LoginState(str, Enum):
    AUTHENTICATED = "authenticated"
    UNAUTHENTICATED = "unauthenticated"
    INDETERMINATE = "indeterminate"
    VERIFICATION_REQUIRED = "verification_required"


class FetchState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    EMPTY = "empty"
    RATE_LIMITED = "rate_limited"
    VERIFICATION_REQUIRED = "verification_required"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


class FetchSource(str, Enum):
    API = "api"
    BROWSER = "browser"
    NONE = "none"


@dataclass(frozen=True)
class FetchOutcome:
    state: FetchState
    source: FetchSource
    response_class: str
    items: Tuple[dict[str, Any], ...] = ()
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    retryable: bool = False
