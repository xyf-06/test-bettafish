# ReportEngine Run Manifest Coordination Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make ReportEngine consume only exact completed artifacts for the current `run_id` and persist its own report lifecycle.

**Architecture:** Extend the existing `RunManifestStore` to admit a `report` owner, add a read-only dependency coordinator around the three analysis manifests, and bind Flask/frontend report operations to the current run. Forum remains optional and unbound global logs are excluded.

**Tech Stack:** Python dataclasses, Flask, atomic JSON manifests, SHA-256 validation, vanilla JavaScript, pytest.

---

### Task 1: Extend Shared Manifest Ownership

**Files:**
- Modify: `SingleEngineApp/run_state.py`
- Test: `tests/test_streamlit_run_state.py`

- [ ] Write a failing test that `RunManifestStore` accepts `engine="report"` while still rejecting unknown engines.
- [ ] Implement the controlled engine-name extension without changing schema version 1.
- [ ] Run `pytest tests/test_streamlit_run_state.py -q`.

### Task 2: Add Exact Dependency Coordination

**Files:**
- Create: `ReportEngine/run_manifest.py`
- Create: `tests/test_report_run_manifest.py`

- [ ] Write failing tests for ready, waiting, failed, query mismatch, path escape, missing file, and digest mismatch states.
- [ ] Implement `ReportRunCoordinator.inspect_dependencies(run_id, query)` and `load_inputs(...)` using exact manifest paths.
- [ ] Make Forum optional and return an empty forum context.
- [ ] Run `pytest tests/test_report_run_manifest.py -q`.

### Task 3: Persist Report Lifecycle And Idempotency

**Files:**
- Modify: `ReportEngine/flask_interface.py`
- Test: `tests/test_report_flask_manifest.py`

- [ ] Write failing API tests requiring `run_id`, preventing duplicate model calls, and restoring running/completed/failed report manifests.
- [ ] Create `report.json` before model execution and mark it completed or failed afterward.
- [ ] Bind task identity and API responses to `run_id`; stop returning synthetic completed progress for unknown tasks.
- [ ] Run `pytest tests/test_report_flask_manifest.py -q`.

### Task 4: Bind Frontend To Current Run

**Files:**
- Modify: `templates/index.html`
- Test: `tests/test_main_page_run_id.py`

- [ ] Write failing source-contract tests for `run_id` and query on status/generate requests.
- [ ] Auto-trigger only when the exact run reports `ready`; recover report state by the current run.
- [ ] Run `pytest tests/test_main_page_run_id.py -q`.

### Task 5: Add Timeout And Explicit Failure States

**Files:**
- Modify: `ReportEngine/run_manifest.py`
- Modify: `ReportEngine/utils/config.py`
- Test: `tests/test_report_run_manifest.py`

- [ ] Write failing tests for dependency timeout and required-engine failure.
- [ ] Add a bounded readiness timeout and fail-closed three-engine policy.
- [ ] Run the manifest and Flask tests.

### Task 6: Remove Legacy Production Readiness

**Files:**
- Modify: `ReportEngine/agent.py`
- Modify: `ReportEngine/flask_interface.py`
- Test: `tests/test_report_run_manifest.py`

- [ ] Write a failing regression proving old directory counts and latest files cannot unlock or feed a run.
- [ ] Remove `FileCountBaseline`, `check_input_files()`, and `get_latest_files()` from production report orchestration.
- [ ] Keep historical access separate from automatic generation.

### Task 7: Full Verification

- [ ] Run all run-state, ReportEngine API, frontend run-id, and existing ReportEngine tests.
- [ ] Run `python -m compileall -q SingleEngineApp ReportEngine`.
- [ ] Run `git diff --check -- SingleEngineApp ReportEngine templates tests`.
- [ ] Confirm production code has no `FileCountBaseline` or `get_latest_files` references.
