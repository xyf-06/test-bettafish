"""Stable error types used by the research orchestration layers."""

from __future__ import annotations


class ResearchError(Exception):
    """A classified research failure with a stable orchestration contract."""

    error_code = "RUNTIME_FAILURE"
    category = "fatal"

    failure_stage = "runtime"
    task_action = "fail_task"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        category: str | None = None,
        failure_stage: str | None = None,
        task_action: str | None = None,
        attempts_used: int = 0,
        reason_codes=(),
    ):
        super().__init__(message)
        if error_code is not None:
            self.error_code = error_code
        if category is not None:
            self.category = category
        if failure_stage is not None:
            self.failure_stage = failure_stage
        if task_action is not None:
            self.task_action = task_action
        self.attempts_used = max(0, int(attempts_used))
        self.reason_codes = tuple(str(code) for code in reason_codes if str(code))

    @property
    def paragraph_degradable(self) -> bool:
        return self.category == "degradable"


class EvidenceGuardError(ResearchError, ValueError):
    """A deterministic evidence validation failure."""

    error_code = "CATALOG_INTEGRITY"
    category = "fatal"


class EvidenceInsufficientError(EvidenceGuardError):
    error_code = "EVIDENCE_INSUFFICIENT"
    category = "degradable"
    failure_stage = "evidence_readiness"
    task_action = "degrade_paragraph"


class AllParagraphsInsufficientError(EvidenceGuardError):
    """The task has no publishable grounded paragraph."""

    error_code = "EVIDENCE_INSUFFICIENT"
    category = "fatal"
    failure_stage = "final_report"
    task_action = "fail_task"


class ModelOutputUngroundedError(EvidenceGuardError):
    error_code = "MODEL_OUTPUT_UNGROUNDED"
    category = "degradable"
    failure_stage = "summary_generation"
    task_action = "degrade_paragraph"


class CatalogIntegrityError(EvidenceGuardError):
    error_code = "CATALOG_INTEGRITY"
    category = "fatal"
    failure_stage = "evidence_catalog"
    task_action = "fail_task"


class PolicyInvalidError(ResearchError):
    error_code = "POLICY_INVALID"
    category = "fatal"
    failure_stage = "evidence_policy"


class PromptBudgetUnsatisfiableError(ResearchError):
    error_code = "PROMPT_BUDGET_UNSATISFIABLE"
    category = "fatal"
    failure_stage = "prompt_evidence_view"


class RuntimeResearchError(ResearchError, RuntimeError):
    error_code = "RUNTIME_FAILURE"
    category = "fatal"
    failure_stage = "runtime"


PARAGRAPH_DEGRADABLE_ERROR_CODES = frozenset({
    EvidenceInsufficientError.error_code,
    ModelOutputUngroundedError.error_code,
})
