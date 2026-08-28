# Structured Crawl Platform Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Complete the unfinished fixes in `docs/structured-crawl-platform-fix-implementation-report.md` in its required order, without weakening evidence ownership, retry bounds, or live-acceptance safety limits.

**Architecture:** Keep the existing internal execution state machine for orchestration, while making login and fetch outcomes explicit and durable at the control-plane boundary. Platform adapters return bounded, classified diagnostics; the worker persists those classifications; evidence links snapshot all task and source bindings; reports consume only accepted, source-backed evidence.

**Tech Stack:** Python 3.10, pytest, SQLite, SQLAlchemy, Playwright, MediaCrawler, MCP structured-crawl runtime.

---

## File Map

- `mcp_server/platform_outcomes.py`: canonical login/fetch enums and immutable outcomes.
- `mcp_server/error_codes.py`: stable platform classification codes and legacy aliases.
- `mcp_server/platform_status.py`: orchestration transitions and aggregate terminal status.
- `mcp_server/crawl_job_store.py`: durable platform outcome fields and legacy migrations.
- `mcp_server/crawl_evidence.py`: evidence identity/source snapshots and SQLite migrations.
- `mcp_server/sqlalchemy_evidence.py`: SQLAlchemy evidence identity/source snapshots and legacy content-table compatibility.
- `mcp_server/crawl_reports.py`: accepted, source-backed evidence publication gate.
- `mcp_server/platform_login.py`, `mcp_server/crawl_service.py`, `mcp_server/runtime_factory.py`: unified public login states.
- `mcp_server/mindspider_worker.py`: map login/process/evidence results to durable platform outcomes.
- `MindSpider/DeepSentimentCrawling/MediaCrawler/tools/session_probe.py`: combined login decisions and bounded verification recovery.
- `MindSpider/DeepSentimentCrawling/MediaCrawler/tools/session_sync.py`: cookie and local-storage synchronization.
- `MindSpider/DeepSentimentCrawling/MediaCrawler/tools/response_diagnostics.py`: redacted response summaries and browser/API cross-check classifications.
- `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/weibo/{client,core}.py`: reliable empty versus API soft-block classification.
- `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/douyin/{client,core}.py`: whitelist parsing, redacted diagnostics, and cross-check classification.
- `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/xhs/{client,core}.py`: bounded 461/471 verification recovery.
- `scripts/run_five_platform_acceptance.py`: one bounded live acceptance run and per-platform result serialization.

### Task 1: Canonical State and Error Semantics

- [x] Add failing tests proving all four login states, all eight fetch states, all eight report error codes, and terminal isolation for `verification_required` and `rate_limited`.
- [x] Run `pytest -s -p no:cacheprovider tests/test_platform_state_model.py tests/test_platform_status.py --tb=short` and confirm the new assertions fail for missing semantics.
- [x] Add the missing `PLATFORM_LOGIN_INDETERMINATE` code, preserve legacy aliases, accept `verification_required` as a public login result, and make verification/rate-limit terminal outcomes aggregate without changing another platform.
- [x] Re-run the focused tests and confirm they pass.

### Task 2: Durable Control Plane and Evidence Bindings

- [x] Add failing migration tests for old `crawl_platform_runs`, old evidence-link tables, and content tables that contain `add_ts` but not `last_modify_ts`.
- [x] Add failing evidence tests requiring `job_id`, `query_keyword`, `fetch_source`, `fetched_at`, and a non-empty source URL snapshot on every accepted link.
- [x] Run `pytest -s -p no:cacheprovider tests/test_crawl_job_store.py tests/test_crawl_evidence_repository.py tests/test_sqlalchemy_evidence_backend.py tests/test_crawl_report_bindings.py --tb=short` and confirm the intended failures.
- [x] Implement additive SQLite/SQLAlchemy migrations with historical defaults; choose `last_modify_ts` when present and `add_ts` otherwise.
- [x] Persist task/query/source snapshots on evidence links and reject accepted evidence with no original URL.
- [x] Make report publication reject any item that is unaccepted, cross-task, cross-contract, missing its job binding, or missing its source URL.
- [x] Re-run the focused tests and confirm they pass.

### Task 3: Unified Login and Session Probing

- [x] Add failing tests for page-login-control precedence, API-empty not implying logout, verification responses, indeterminate probes, cookie/local-storage sync, and serialized browser access.
- [x] Run `pytest -s -p no:cacheprovider tests/test_platform_login.py tests/test_mindspider_session_probe.py tests/test_xhs_login_probe.py tests/test_session_sync.py --tb=short` and confirm the new tests fail.
- [x] Implement the probe order: page URL/visibility, login controls, cookie sync, local-storage sync, lightweight API probe, combined decision.
- [x] Permit a browser interaction only with explicit opt-in and bound all waits/re-probes; never reinterpret an empty search list as unauthenticated.
- [x] Re-run the focused tests and confirm they pass.

### Task 4: Platform Error Classification and Cross-Checks

- [x] Add failing tests for Weibo API/browser empty agreement and disagreement, Douyin whitelist parsing/schema changes/redacted summaries, and XHS 461/471 one-shot verification recovery.
- [x] Run the available focused platform diagnostic, XHS verification, error-classification, login-probe, and session-sync tests and confirm they fail for missing behavior.
- [x] Add a globally bounded browser cross-check helper shared by Weibo and Douyin.
- [x] Classify both-empty as `PLATFORM_BUSINESS_EMPTY`, browser-result/API-empty as `PLATFORM_API_SOFT_BLOCK`, and malformed known responses as `PLATFORM_SCHEMA_CHANGED`.
- [x] Log only HTTP status, top-level keys, value types, and collection counts; never log cookies, tokens, signatures, response bodies, verification IDs, or user content.
- [x] Stop XHS 461/471 automatic retry, retain the browser only for explicit interactive recovery, synchronize session state, and perform exactly one lightweight re-probe.
- [x] Re-run the focused tests and confirm they pass.

### Task 5: Worker, Evidence, and Report End-to-End Constraints

- [x] Add failing tests proving each platform outcome is isolated, verification/rate-limit/schema-change survive subprocess boundaries, empty outcomes create no evidence, and reports cite only accepted source-backed items.
- [x] Run the worker/evidence/report integration tests and confirm the new tests fail for missing propagation.
- [x] Add a machine-readable, redacted platform outcome record to the child-process contract and parse it in the runner.
- [x] Persist the classified login/fetch/source/reason fields in the worker without changing sibling platform rows.
- [x] Re-run the worker/evidence/report integration tests and confirm they pass.

### Task 6: Automated Regression and One Live Acceptance

- [x] Run the complete focused suite from the report, then the full local `tests` suite with bytecode and pytest cache disabled. Final results: 269 focused and 322 full-suite tests passed.
- [x] Scan generated logs and tracked diffs for `XYS_`, cookies, tokens, passwords, verification UUIDs, or raw response bodies.
- [x] Only if local verification is green, run `scripts/run_five_platform_acceptance.py` once for topic `人工智能`, five platforms, one public item each, no comments/media/interactions, 300 seconds per platform, and 1800 seconds overall. The one allowed invocation stopped during pre-crawl MySQL schema initialization, before creating a crawl or contacting any platform.
- [ ] Record each platform as one of `pass`, `empty`, `verification_required`, `unauthenticated`, `rate_limited`, `schema_changed`, `failed`, or `timed_out`; never turn an empty result into a platform fact.
- [x] Verify all owned child processes exited and preserve `.bettafish` evidence/logs for rollback. The stopped invocation created no owned child process; exact-worktree inspection found zero live owned processes.
- [x] Re-read the implementation report line by line and record any environment-only acceptance gaps without claiming them complete.

The per-platform result item remains open because the one allowed invocation produced no
`crawl_id`, platform row, or platform page. The MySQL/MariaDB `TEXT` migration incompatibility
found by that invocation is fixed and the target schema has been initialized successfully, but a
new live run requires a separately authorized acceptance window.

## Rollback Boundary

Stop new live jobs, preserve `.bettafish`, record the current crawl/job IDs and process ledger, and revert only commits belonging to this implementation. Never reset the worktree, bulk-kill processes by name, or delete control-plane/evidence databases.
