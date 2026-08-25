"""Stable error types for Report Engine boundaries."""

from typing import Any, Mapping, Optional


class ReportEngineError(RuntimeError):
    """A classified Report Engine failure safe to handle across boundaries."""

    def __init__(
        self,
        code: str,
        message: Optional[str] = None,
        *,
        retryable: bool = False,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.code = code
        self.retryable = retryable
        self.details = dict(details or {})
        super().__init__(message or code)


def llm_error(
    code: str,
    message: Optional[str] = None,
    *,
    retryable: bool = False,
    details: Optional[Mapping[str, Any]] = None,
) -> ReportEngineError:
    """Create a classified LLM boundary error."""
    return ReportEngineError(
        code,
        message,
        retryable=retryable,
        details=details,
    )
