# Evidence Readiness and Paragraph Degradation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add an upstream evidence-capability check, typed failure classification, controlled summary correction, and paragraph-level degradation without weakening EvidenceGuard.

**Architecture:** EvidenceReadiness evaluates complete source title/content before any LLM call. Summary generation raises typed degradable errors only for evidence insufficiency or exhausted ungrounded model output; the Agent converts those errors into an explicit paragraph state and fixed fallback text. Catalog, runtime, policy, and prompt-budget failures remain fatal. Final formatting accepts only explicit grounded paragraphs or the exact fallback string.

**Tech Stack:** Python dataclasses, existing unittest/pytest suite, Loguru.

---

### Task 1: Add typed research errors and readiness evaluation

**Files:**
- Create: `InsightEngine/utils/research_errors.py`
- Create: `InsightEngine/utils/evidence_readiness.py`
- Test: `tests/test_insight_evidence_readiness.py`

- [ ] Write failing tests for empty/bodyless evidence, one direct source, three independent qualitative sources, duplicate-author sources, and aggregate claims without a denominator.
- [ ] Run `pytest tests/test_insight_evidence_readiness.py -q` and verify the new module/API is missing.
- [ ] Implement `ReadinessResult`, `evaluate_evidence_readiness`, stable reason codes, and typed errors with `error_code`, `category`, and `paragraph_degradable`.
- [ ] Run the focused tests and verify they pass.

### Task 2: Extend paragraph state and classify summary failures

**Files:**
- Modify: `InsightEngine/state/state.py`
- Modify: `InsightEngine/state/__init__.py`
- Modify: `InsightEngine/utils/evidence_guard.py`
- Test: `tests/test_insight_evidence_guard.py`

- [ ] Add failing tests for state round-trip of `summary_status`, `evidence_refs`, and `failure_code`, plus classification of guard failures versus runtime failures.
- [ ] Run the focused tests and verify the new state fields/classification fail.
- [ ] Add explicit `pending | grounded | evidence_insufficient` state fields and backward-compatible serialization. Preserve rejected candidates out of state.
- [ ] Make EvidenceGuard output `MODEL_OUTPUT_UNGROUNDED` while leaving catalog/validation/runtime failures fatal.
- [ ] Run focused state and guard tests.

### Task 3: Add readiness gate, correction constraints, and paragraph degradation

**Files:**
- Modify: `InsightEngine/nodes/summary_node.py`
- Modify: `InsightEngine/agent.py`
- Test: `tests/test_insight_evidence_guard.py`

- [ ] Add failing tests proving insufficient readiness makes zero LLM calls, retry exhaustion writes only the fixed fallback through `mutate_state`, and fatal errors still propagate.
- [ ] Run the focused tests and verify the current implementation still raises/aborts.
- [ ] Gate the first summary before LLM invocation, pass allowed claim types/reason codes to prompts, and explicitly prohibit evidence-missing disclaimers.
- [ ] Convert exhausted `MODEL_OUTPUT_UNGROUNDED` and readiness insufficiency into paragraph state `evidence_insufficient`; continue processing later paragraphs. Keep transport and integrity errors fatal.
- [ ] Skip reflection for degraded paragraphs and mark only explicit valid states completed.
- [ ] Run focused tests.

### Task 4: Make final formatting status-aware

**Files:**
- Modify: `InsightEngine/nodes/formatting_node.py`
- Modify: `InsightEngine/agent.py`
- Test: `tests/test_insight_evidence_guard.py`

- [ ] Add failing tests for mixed grounded/degraded reports, rejection of a forged fallback string on a grounded paragraph, and failure when every paragraph is degraded.
- [ ] Run focused tests and verify formatting rejects degraded state today.
- [ ] Accept the exact fallback only when `summary_status == evidence_insufficient`; re-run EvidenceGuard only for grounded paragraphs.
- [ ] Reject all-degraded reports and preserve fatal final-audit failures.
- [ ] Run focused formatter and agent tests.

### Task 5: Full verification

**Files:**
- No new production files.

- [ ] Run `pytest tests/test_insight_evidence_readiness.py tests/test_insight_evidence_guard.py tests/test_insight_evidence_content_contract.py -q`.
- [ ] Run the complete test suite with `pytest -q`.
- [ ] Run `python -m compileall InsightEngine` and `git diff --check`.
- [ ] Review the diff to confirm unrelated MindSpider/MCP worktree changes were not modified.
