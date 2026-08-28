# Structured Crawl MCP Baseline

Recorded on 2026-08-12 before completing phases 0-7.

## Repository

- Worktree: `E:\BETTAFISH_SSH_4090_RTC\.worktrees\structured-crawl-mcp`
- Branch: `feat/structured-crawl-mcp`
- Baseline HEAD: `eb881beb34dc9f5452153d2b7be4344828b037d5`
- Main HEAD at inspection: `ea0325e3c48d913a89e7def33f744818c4e033dd`
- Existing committed structured-crawl change: 27 files, 3,128 insertions, 1 deletion relative to `main`

## Existing Worktree Changes

The baseline contained 27 modified tracked files and two pre-existing untracked implementation files:

- `mcp_server/sqlalchemy_evidence.py`
- `tests/test_sqlalchemy_evidence_backend.py`

The modified tracked files cover the existing Insight evidence guard, QueryContract/realtime prefetch, platform login/session/CDP behavior, crawler limits, and their tests. These changes are preserved and must be staged explicitly by path when they are intentionally included.

## Baseline Verification

Command:

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest -s -p no:cacheprovider `
  tests/test_query_contract_identity.py `
  tests/test_crawl_job_store.py `
  tests/test_platform_status.py `
  tests/test_crawl_evidence_repository.py `
  tests/test_structured_crawl_tools.py `
  tests/test_mcp_tool_registry_parity.py `
  tests/test_mediacrawler_structured_cli.py `
  tests/test_mediacrawler_structured_entry.py `
  tests/test_mindspider_background_executor.py `
  tests/test_mindspider_process_runner.py `
  tests/test_process_supervisor.py --tb=short
```

Result: 71 tests collected and passed with exit code 0. The default pytest capture mode failed during teardown in the local pytest runtime, so verification uses `-s` to disable capture.

## Exclusions

The implementation must not stage or migrate `.env*`, cookies, browser profiles, databases, reports, logs, PID files, `.mcp_jobs`, or other runtime job state. No secret values are recorded in this baseline.

## Final Verification

Recorded on 2026-08-13 in the isolated `feat/structured-crawl-mcp` worktree at
committed HEAD `d8657e6143efc3c39e472137c0e296f95b646766`, with the reviewed worktree
changes still intentionally uncommitted.

### Verified locally

- Structured core unit/integration suite: 107 tests passed, exit code 0.
- MediaCrawler session, login decision, and requested-limit suite: 7 tests passed from
  the MediaCrawler runtime directory, exit code 0.
- Insight evidence/theme/import suite: 46 tests passed, exit code 0.
- MCP registry/transport/path suite: 11 tests passed, exit code 0.
- Windows Job Object suite: 2 tests passed, exit code 0.
- Total across the non-overlapping verification groups above: 173 tests passed.
- Production source memory compilation: 33 changed modules compiled successfully without
  bytecode writes.
- Production imports: all structured crawl modules and `InsightEngine.agent` imported successfully.
- Windows Job Object: fake backend behavior and a bounded real child-process kill-on-close smoke test passed.
- `git diff --check`: exit code 0.
- Changed-path exclusion scan: no `.env*`, cookie/profile directories, databases, reports,
  logs, PID files, or `.mcp_jobs` paths are present in the worktree change list.
- Pytest cache and Python bytecode writes were disabled for verification commands.

The structured suite includes tests for the five MindSpider content table mappings
(`wb`, `zhihu`, `bili`, `xhs`, `dy`), crawl/contract evidence ownership, rejected
evidence persistence, deterministic relevance scores, report contract ownership,
accepted-evidence-only Insight input, audit redaction, feature flags, shadow mode,
rollout thresholds, platform circuit breaking, recovery, process identity, and stdio/HTTP
schema parity.

The MediaCrawler test group must run with
`MindSpider/DeepSentimentCrawling/MediaCrawler` as its working directory because the upstream
Douyin signing module loads `libs/douyin.js` relative to the process working directory. The
verification still emits upstream SQLAlchemy/Matplotlib deprecation warnings and cache cleanup
coroutine warnings after pytest exits; these are recorded as non-blocking technical debt rather
than treated as production acceptance.

### Pending environment acceptance

The following are not claimed as passed by local tests:

- real authorized login/crawl runs on all five platforms;
- real MySQL and PostgreSQL schema/link/readback verification;
- interactive QR/profile browser login with real accounts;
- external platform rate limiting and network disconnect fault injection;
- database disconnect and half-write reconciliation against a real service database;
- full machine reboot recovery scan;
- staged shadow traffic, per-platform production rollout, threshold observation, and rollback drill.

These items require credentials, external services, browser interaction, deliberate network
faults, or a machine reboot. They remain rollout blockers until executed in an authorized
acceptance environment and recorded separately.
