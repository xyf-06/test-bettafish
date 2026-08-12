# Structured Crawl MCP Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete phases 0-5 of the approved structured crawl MCP design, then implement report ownership and controlled rollout in phases 6-7.

**Architecture:** Keep the existing shared MCP tool registry and durable SQLite control plane. Add one runtime composition root that wires platform-isolated MindSpider workers, login probes, the configured content database evidence repository, process supervision, and report generation while preserving strict `job_id`/`crawl_id`/`contract_id` ownership. Feature flags default off and never fall back to unscoped historical evidence.

**Tech Stack:** Python 3.10, pytest, SQLite WAL, SQLAlchemy, MindSpider MediaCrawler, stdio MCP, Streamable HTTP MCP.

---

### Task 1: Freeze and verify the migration baseline

**Files:**
- Create: `docs/superpowers/plans/2026-08-12-structured-crawl-mcp-baseline.md`
- Test: existing structured crawl test suite

- [ ] Record branch, HEAD, `git status --porcelain=v2`, committed file list, and the pre-existing uncommitted file list without copying secrets or runtime artifacts.
- [ ] Run the 71 existing structured crawl tests with bytecode and pytest cache disabled.
- [ ] Record that `.env*`, cookies, profiles, databases, reports, logs, PID files, and job files remain outside commits.
- [ ] Commit only the baseline document and this plan.

### Task 2: Complete the public error and identity contract

**Files:**
- Modify: `mcp_server/error_codes.py`
- Modify: `mcp_server/crawl_contracts.py`
- Modify: `mcp_server/crawl_job_store.py`
- Test: `tests/test_structured_crawl_tools.py`
- Test: `tests/test_crawl_job_store.py`

- [ ] Add failing tests requiring all documented stable error codes and a generated `job_id` stored beside every `crawl_id` and `contract_id`.
- [ ] Verify failures are caused by missing codes and missing job identity.
- [ ] Add the stable code constants and persist/return `job_id` without accepting client-selected IDs.
- [ ] Run the focused tests and commit the identity/error-contract change.

### Task 3: Wire a real structured crawl runtime

**Files:**
- Create: `mcp_server/runtime_factory.py`
- Modify: `mcp_server/crawl_service.py`
- Modify: `mcp_server/tool_registry.py`
- Modify: `mcp_server/mindspider_worker.py`
- Test: `tests/test_structured_crawl_runtime.py`
- Test: `tests/test_mcp_tool_registry_parity.py`

- [ ] Add failing composition tests proving the default runtime does not use `NoBrowserExecutor`, `IndeterminateLoginProbe`, or `UnconfiguredEvidenceRepository` when structured crawling is enabled.
- [ ] Verify the new tests fail against the current placeholder service.
- [ ] Build a lazy composition root using configured Python, MediaCrawler root, DB backend, login probes, evidence repository/verifier, process inspector/terminator, and background executor.
- [ ] Keep disabled mode explicit and return a stable configuration error instead of creating a fake successful crawl.
- [ ] Verify stdio and HTTP resolve the same tool schemas and runtime behavior, then commit.

### Task 4: Complete durable state, event reduction, heartbeat, and recovery

**Files:**
- Modify: `mcp_server/crawl_job_store.py`
- Modify: `mcp_server/platform_status.py`
- Create: `mcp_server/crawl_recovery.py`
- Test: `tests/test_crawl_job_store.py`
- Test: `tests/test_platform_status.py`
- Create: `tests/test_crawl_recovery.py`

- [ ] Add failing tests for duplicate events, sequence gaps/old events, terminal-state non-regression, stale heartbeat detection, live-worker recovery windows, dead-worker retry/failure, and restart scans.
- [ ] Implement atomic event application so accepted events update platform state/counts exactly once.
- [ ] Implement read-only stale classification and an explicit recovery scan that verifies recorded process identity before retrying or failing a worker.
- [ ] Run focused state/recovery tests and commit.

### Task 5: Complete platform login isolation and interactive login coordination

**Files:**
- Create: `mcp_server/platform_login.py`
- Modify: `mcp_server/mindspider_worker.py`
- Modify: `mcp_server/runtime_factory.py`
- Test: `tests/test_platform_login.py`
- Test: `tests/test_mindspider_background_executor.py`

- [ ] Add failing tests for independent three-state probes, bounded indeterminate retries, serialized QR/profile login, platform-specific locks/timeouts, and one waiting platform not blocking authenticated platforms.
- [ ] Implement a five-platform probe registry and a single interactive-login coordinator keyed by platform and crawl ID.
- [ ] Ensure `unauthenticated` may enter interactive login, while `indeterminate` only retries within budget and never pretends to be authenticated.
- [ ] Run focused login/worker tests and commit.

### Task 6: Complete content-database evidence linking and relevance gates

**Files:**
- Modify: `mcp_server/sqlalchemy_evidence.py`
- Modify: `mcp_server/runtime_factory.py`
- Modify: `mcp_server/mindspider_worker.py`
- Test: `tests/test_sqlalchemy_evidence_backend.py`
- Create: `tests/test_structured_evidence_integration.py`

- [ ] Preserve and review the existing uncommitted SQLAlchemy evidence work before editing it.
- [ ] Add failing tests for all five platform tables, current fetch-window/keyword selection, topic-or-alias relevance, facet/threshold acceptance, rejected-link persistence, source URL/ID requirements, and contract mismatch failure.
- [ ] Add backend selection for the actual configured MindSpider database; initialize evidence links in that backend and never silently substitute an empty repository.
- [ ] Ensure verification returns all seven deterministic counters and requires a successful link readback before `database_verified`.
- [ ] Run evidence integration tests and commit only the reviewed evidence files.

### Task 7: Complete safe cancellation and platform process ownership

**Files:**
- Modify: `mcp_server/process_supervisor.py`
- Modify: `mcp_server/mindspider_process_runner.py`
- Modify: `mcp_server/crawl_service.py`
- Create: `mcp_server/windows_job_object.py`
- Test: `tests/test_process_supervisor.py`
- Test: `tests/test_mindspider_process_runner.py`
- Create: `tests/test_windows_job_object.py`

- [ ] Add failing tests for parent PID recording, owned descendant cleanup, borrowed preservation, identity mismatch, cleanup failure propagation, idempotent cancellation, and Windows Job Object assignment.
- [ ] Record `parent_pid` and use a Windows Job Object for owned process trees, with process-group fallback on non-Windows systems.
- [ ] Make cancellation wait for cleanup confirmation and return `PROCESS_CLEANUP_FAILED` when descendants remain.
- [ ] Run unit tests plus a bounded Windows child-process smoke test and commit.

### Task 8: Bind Insight and reports to accepted crawl evidence

**Files:**
- Create: `mcp_server/crawl_reports.py`
- Modify: `mcp_server/crawl_job_store.py`
- Modify: `mcp_server/crawl_service.py`
- Modify: `InsightEngine/agent.py`
- Modify: `InsightEngine/state/state.py`
- Modify: `mcp_server/bettafish_mcp.py`
- Modify: `mcp_server/bettafish_mcp_streamable_http.py`
- Create: `tests/test_crawl_report_bindings.py`
- Create: `tests/test_structured_insight_evidence.py`

- [ ] Add failing tests requiring report metadata (`job_id`, `crawl_id`, `contract_id`, `evidence_ids`, `generated_at`), accepted-evidence-only Insight input, deterministic numeric aggregates, and `NO_RELEVANT_EVIDENCE` for zero accepted evidence.
- [ ] Add `crawl_report_bindings` and transactional report binding with path containment and metadata verification.
- [ ] Add an explicit structured Insight entry point that receives current evidence records/IDs; do not re-query by original prompt.
- [ ] Remove latest-report fallback from structured crawl status/read paths while preserving explicitly separate legacy report tools.
- [ ] Verify concurrent crawls cannot read each other's report or evidence and commit.

### Task 9: Add feature flags, shadow mode, auditing, and rollback controls

**Files:**
- Create: `mcp_server/structured_crawl_config.py`
- Create: `mcp_server/crawl_audit.py`
- Modify: `mcp_server/runtime_factory.py`
- Modify: `mcp_server/crawl_service.py`
- Create: `tests/test_structured_crawl_flags.py`
- Create: `tests/test_crawl_audit.py`
- Create: `docs/superpowers/plans/2026-08-12-structured-crawl-rollout.md`

- [ ] Add failing tests for the four documented feature flags, default-off behavior, shadow mode blocking publication, per-platform circuit breaking, secret redaction, and no downgrade to unscoped evidence.
- [ ] Implement typed flag parsing and audit events for task, login, cancellation, evidence, report, and cleanup operations.
- [ ] Encode the documented stop thresholds as observable decisions; do not add a distributed queue or external monitoring dependency.
- [ ] Document enable, rollback, ownership, metric dependency, and removal date for each flag, then commit.

### Task 10: Full verification and staged acceptance

**Files:**
- Modify: `docs/superpowers/plans/2026-08-12-structured-crawl-mcp-baseline.md`

- [ ] Run all structured unit and integration tests with no cache/bytecode writes.
- [ ] Run existing Insight evidence/theme tests and MCP transport tests.
- [ ] Run compile/import checks for every new production module.
- [ ] Inspect `git diff --check`, staged paths, and secret/runtime-artifact exclusions.
- [ ] Record tests that require real platform credentials, real MySQL/PostgreSQL, browser interaction, network faults, or machine reboot as pending environment acceptance rather than claiming they passed.
- [ ] Commit the verification record; keep the branch isolated until the user chooses merge/PR/retention.
