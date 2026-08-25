# Streamlit Run State Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep Query, Media, and Insight reports visible across Streamlit reruns and recover the exact completed run after browser or process restart without repeating model calls.

**Architecture:** A Streamlit-independent `RunManifestStore` owns strict per-engine manifests under `.bettafish/runs/<run_id>/<engine>.json`, atomic persistence, path containment, digest checks, and a pure action decision. Each page stores a run-scoped view in `st.session_state`, restores only manifest-bound reports, and renders from an Engine `State`; the main page creates and preserves one shared `run_id` for all three iframes.

**Tech Stack:** Python dataclasses and standard library (`json`, `hashlib`, `tempfile`, `os.replace`, `pathlib`), Streamlit, vanilla JavaScript History/Crypto APIs, pytest.

---

### Task 1: Shared Run Manifest Contract

**Files:**
- Create: `SingleEngineApp/run_state.py`
- Create: `tests/test_streamlit_run_state.py`

- [ ] **Step 1: Write failing tests for IDs, atomic manifests, decisions, and exact recovery**

Tests instantiate `RunManifestStore(project_root=tmp_path)`, create separate query/media/insight paths, reject invalid IDs and unknown fields, verify `running/completed/failed` transitions, and assert `decide_run_action()` returns only `start`, `display`, `recover`, `status`, or `wait`. Completed recovery must validate query, engine, contained report/state paths, UTF-8 nonempty content, SHA-256, loaded State query/completion/final report, and must never glob the output directory.

- [ ] **Step 2: Verify RED**

Run: `python -m pytest tests/test_streamlit_run_state.py -q`

Expected: FAIL because `SingleEngineApp.run_state` does not exist.

- [ ] **Step 3: Implement the strict shared module**

Implement frozen `RunManifest`, `RestoredRun`, `RunStateError`, `RunManifestStore`, `execution_key(engine, run_id)`, `view_key(engine, run_id)`, and `decide_run_action(session, manifest, engine, run_id, query, auto_search)`. Use exact schema keys, allowed engines/statuses, ASCII run IDs, same-directory binary atomic writes, safe relative paths, and deterministic SHA-256.

- [ ] **Step 4: Verify GREEN and compile**

Run: `python -m pytest tests/test_streamlit_run_state.py -q`

Expected: PASS.

Run: `python -m compileall -q SingleEngineApp/run_state.py`

Expected: exit code 0.

### Task 2: Exact Save-Path Contracts

**Files:**
- Modify: `QueryEngine/agent.py`
- Modify: `MediaEngine/agent.py`
- Modify: `InsightEngine/agent.py`
- Create: `tests/test_engine_report_save_paths.py`

- [ ] **Step 1: Write failing path-return tests**

Create agents with temporary output directories and minimal completed State. Assert `_save_report()` returns exactly `{"report_path": ..., "state_path": ...}`, both paths exist, point inside the configured directory, and the saved State contains the report. Verify behavior when intermediate states are disabled returns `state_path: None`, which pages reject as non-recoverable completion.

- [ ] **Step 2: Verify RED**

Run: `python -m pytest tests/test_engine_report_save_paths.py -q`

Expected: FAIL because save methods return `None`.

- [ ] **Step 3: Return exact paths without scanning**

Update each `_save_report()` to return resolved project-relative POSIX paths for the report and optional State file. Preserve existing names, contents, logging, progress emission, and all unrelated Insight error/evidence changes.

- [ ] **Step 4: Verify GREEN**

Run: `python -m pytest tests/test_engine_report_save_paths.py -q`

Expected: PASS.

### Task 3: Shared Streamlit Page Controller and Three Engine Integration

**Files:**
- Create: `SingleEngineApp/run_page.py`
- Modify: `SingleEngineApp/query_engine_streamlit_app.py`
- Modify: `SingleEngineApp/media_engine_streamlit_app.py`
- Modify: `SingleEngineApp/insight_engine_streamlit_app.py`
- Create: `tests/test_streamlit_run_page.py`

- [ ] **Step 1: Write failing controller tests**

Use a fake Streamlit session mapping and fake analysis callback. Verify completed session rerun renders without calling analysis, an empty session recovers a completed manifest, identical run IDs execute once, new run IDs use independent keys, missing manifest plus `auto_search=false` waits, and running/failed manifests show status without implicit rerun.

- [ ] **Step 2: Verify RED**

Run: `python -m pytest tests/test_streamlit_run_page.py -q`

Expected: FAIL because `SingleEngineApp.run_page` does not exist.

- [ ] **Step 3: Implement and integrate one controller**

Implement a Streamlit-light `coordinate_run()` that accepts the session mapping, store, State loader, analysis callback, and render/status callbacks. Each app reads `run_id`, uses engine-scoped keys, and moves rendering to the end of `main()`. Query/Media callbacks retain manual paragraph processing. Insight calls `agent.research(query, save_report=False)` once, then `_save_report()` once; it must not repeat paragraph loops.

- [ ] **Step 4: Verify pages share the controller**

Run: `python -m pytest tests/test_streamlit_run_page.py -q`

Expected: PASS, including static assertions that all three pages import and call `coordinate_run`, use their correct engine name/output directory, and contain no global literal `auto_search_executed` key.

### Task 4: Main Page run_id Propagation

**Files:**
- Modify: `templates/index.html`
- Create: `tests/test_main_page_run_id.py`

- [ ] **Step 1: Write failing static/JavaScript contract tests**

Assert the template defines a unique `createRunId()`, restores `run_id/query` from `URLSearchParams`, persists them through `history.replaceState`, sends one shared run ID to all search iframe URLs with `auto_search=true`, and preloads refresh recovery URLs with `auto_search=false`. Assert app switching only changes display and never rewrites iframe URLs.

- [ ] **Step 2: Verify RED**

Run: `python -m pytest tests/test_main_page_run_id.py -q`

Expected: FAIL because the template has no run ID contract.

- [ ] **Step 3: Implement browser run context**

Add `currentRunId/currentRunQuery`, `createRunId()`, `readRunContext()`, `persistRunContext()`, and `buildEngineUrl()`. Generate one ID per explicit search; use it for all three iframes. On page load, preload the URL-bound run with `auto_search=false`; without a run ID preload the plain Engine URL.

- [ ] **Step 4: Verify GREEN**

Run: `python -m pytest tests/test_main_page_run_id.py -q`

Expected: PASS.

### Task 5: Full Regression and Runtime Verification

**Files:**
- Test: `tests/test_streamlit_run_state.py`
- Test: `tests/test_engine_report_save_paths.py`
- Test: `tests/test_streamlit_run_page.py`
- Test: `tests/test_main_page_run_id.py`

- [ ] **Step 1: Run the complete focused suite**

Run: `python -m pytest tests/test_streamlit_run_state.py tests/test_engine_report_save_paths.py tests/test_streamlit_run_page.py tests/test_main_page_run_id.py -q`

Expected: PASS.

- [ ] **Step 2: Run related imports and compilation**

Run: `python -m pytest tests/test_insight_package_import.py -q`

Expected: PASS.

Run: `python -m compileall -q SingleEngineApp QueryEngine/agent.py MediaEngine/agent.py InsightEngine/agent.py`

Expected: exit code 0.

- [ ] **Step 3: Verify exact restore with three fixture manifests**

Create temporary query/media/insight completed manifests through `RunManifestStore`, load each with its real State loader, and assert all three recover under one run ID without invoking analysis callbacks.

- [ ] **Step 4: Check forbidden fallback and patch hygiene**

Run: `rg -n "glob\(|get_latest|latest_report|auto_search_executed['\"]" SingleEngineApp`

Expected: no report-recovery glob/latest fallback and no global execution key.

Run: `git diff --check -- SingleEngineApp QueryEngine/agent.py MediaEngine/agent.py InsightEngine/agent.py templates/index.html tests/test_streamlit_run_state.py tests/test_engine_report_save_paths.py tests/test_streamlit_run_page.py tests/test_main_page_run_id.py`

Expected: no task-scoped whitespace errors.

