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

Pending completion of tasks 2-10 in `2026-08-12-structured-crawl-mcp-completion.md`.
