# Five-Platform Live Acceptance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Safely run one evidence-grounded structured crawl for `人工智能` across Weibo, Zhihu, Bilibili, Xiaohongshu, and Douyin, persisting no more than one public content item per platform.

**Architecture:** Extend the public crawl contract with explicit browser/login safety controls, let the in-browser MediaCrawler probe be authoritative when the MCP preflight cannot know session state, and pass database settings only through the child environment. A dedicated acceptance driver starts one durable crawl, polls its five isolated platform states, reads current-crawl evidence back from MySQL, verifies owned-process cleanup, and writes a redacted untracked result artifact.

**Tech Stack:** Python 3.10, pytest, Pydantic dataclasses already used by the project, SQLAlchemy/PyMySQL, MediaCrawler/Playwright CDP, Windows Job Objects, SQLite control-plane store, MySQL content/evidence store.

---

## Working Tree Rule

The linked worktree is `E:\BETTAFISH_SSH_4090_RTC\.worktrees\structured-crawl-mcp` on `feat/structured-crawl-mcp`. Several production and test files already contain uncommitted user changes. Never use `git add .`, never restore those files, and never commit an entire overlapping file without reviewing the staged diff. Keep implementation edits unstaged until the later Git-integration phase can curate the complete feature patch.

### Task 1: Expose Explicit Safe Runtime Options

**Files:**
- Modify: `mcp_server/crawl_contracts.py`
- Test: `tests/test_crawl_contracts.py`

- [ ] **Step 1: Write failing contract tests**

Add tests that call `parse_start_crawl_request()` with:

```python
{
    "query_contract": {
        "topic": "人工智能",
        "platforms": ["wb", "zhihu", "bili", "xhs", "dy"],
    },
    "max_notes_per_platform": 1,
    "timeout_sec": 300,
    "allow_interactive_login": True,
    "headless": False,
    "get_comments": False,
    "login_type": "qrcode",
}
```

Assert that all four safety controls survive parsing. Add separate rejection tests for a non-boolean interactive flag and unsupported login type.

- [ ] **Step 2: Run the focused tests and confirm RED**

Run:

```powershell
& 'C:\Users\admin\anaconda3\envs\bettafish\python.exe' -m pytest tests/test_crawl_contracts.py -q
```

Expected: the new positive test fails because the fields are currently rejected as unsupported.

- [ ] **Step 3: Add the minimal parser and JSON Schema fields**

Add these request properties and parsed options:

```python
"allow_interactive_login": {"type": "boolean", "default": False},
"headless": {"type": "boolean", "default": True},
"get_comments": {"type": "boolean", "default": False},
"login_type": {"type": "string", "enum": ["qrcode", "phone"], "default": "qrcode"},
```

Use strict boolean validation instead of `bool(value)`, because `bool("false")` is true. Keep `get_comments=False` for acceptance and do not expose cookies through this contract.

- [ ] **Step 4: Run tests and confirm GREEN**

Run the same command. Expected: all contract tests pass.

### Task 2: Delegate Unknown Preflight State to the Real Browser Probe

**Files:**
- Modify: `mcp_server/platform_login.py`
- Modify: `mcp_server/mindspider_worker.py`
- Modify: `mcp_server/mindspider_executor.py`
- Test: `tests/test_platform_login.py`
- Test: `tests/test_mindspider_background_executor.py`
- Test: `tests/test_mediacrawler_structured_cli.py`

- [ ] **Step 1: Write failing orchestration tests**

Cover these behaviors:

```python
def test_indeterminate_preflight_can_delegate_to_browser_when_explicitly_allowed():
    # decision remains non-authenticated and records bounded attempts;
    # worker is allowed to launch the child only because the request opted in.
    ...

def test_indeterminate_preflight_never_launches_browser_without_opt_in():
    ...

def test_interactive_permission_is_child_environment_not_command_line_secret():
    ...

def test_successful_delegated_browser_run_records_authenticated_only_after_exit_zero():
    ...
```

The test process runner must assert `MINDSPIDER_ALLOW_INTERACTIVE_LOGIN=true`, `--get_comment false`, `--headless false`, and `--max_notes 1` without using a real account.

- [ ] **Step 2: Run the tests and confirm RED**

```powershell
& 'C:\Users\admin\anaconda3\envs\bettafish\python.exe' -m pytest tests/test_platform_login.py tests/test_mindspider_background_executor.py tests/test_mediacrawler_structured_cli.py -q
```

Expected: delegation and child-environment assertions fail with the current implementation.

- [ ] **Step 3: Implement an internal browser-delegation decision**

Keep public `check_platform_login` limited to `authenticated`, `unauthenticated`, and `indeterminate`. Internally, when bounded preflight retries remain indeterminate and `allow_interactive_login=True`, return a decision that means “the child browser must perform the authoritative probe.” Do not label it authenticated.

The worker must:

```text
authenticated preflight -> authenticated -> crawling -> run child
unauthenticated + no opt-in -> waiting_login, do not launch
indeterminate + no opt-in -> failed/LOGIN_INDETERMINATE, do not launch
unauthenticated or indeterminate + opt-in -> launch visible child with browser probe enabled
delegated child exit 0 -> authenticated -> crawling -> verifying
delegated child nonzero -> failed with normalized login/crawler error
```

The in-browser platform code already calls `probe_login_state()` after creating its actual client. It continues an authenticated profile, opens QR login only for a confirmed unauthenticated session, and fails on probe errors.

- [ ] **Step 4: Pass interactive permission only via the child environment**

Add a typed `allow_interactive_login: bool` field to `MindSpiderCommand`. Return only this non-secret flag alongside the existing allowlisted database variables:

```python
result["MINDSPIDER_ALLOW_INTERACTIVE_LOGIN"] = (
    "true" if self.allow_interactive_login else "false"
)
```

Do not add cookies, profile data, authorization headers, or passwords to the command line or acceptance output.

- [ ] **Step 5: Run tests and confirm GREEN**

Run the Task 2 test command. Expected: all focused tests pass.

### Task 3: Pass the Existing MySQL Configuration to Owned Children

**Files:**
- Modify: `mcp_server/runtime_factory.py`
- Modify: `mcp_server/mindspider_worker.py`
- Test: `tests/test_structured_crawl_runtime.py`
- Test: `tests/test_mindspider_process_runner.py`

- [ ] **Step 1: Write failing environment-boundary tests**

Build a runtime with an in-memory environment containing `DB_HOST`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, and `DB_PORT`. Assert that the child receives the mapped names below, while logs and argv contain none of their values:

```text
MINDSPIDER_DB_HOST
MINDSPIDER_DB_USER
MINDSPIDER_DB_PASSWORD
MINDSPIDER_DB_NAME
MINDSPIDER_DB_PORT
```

Also assert that unrelated `.env` variables are not copied to the child.

- [ ] **Step 2: Run focused tests and confirm RED**

```powershell
& 'C:\Users\admin\anaconda3\envs\bettafish\python.exe' -m pytest tests/test_structured_crawl_runtime.py tests/test_mindspider_process_runner.py -q
```

Expected: the worker command lacks the mapped database environment.

- [ ] **Step 3: Add the minimal runtime mapping**

Create the five-name mapping in the composition root and inject it into `MindSpiderBackgroundExecutor`. The executor supplies it to every `MindSpiderCommand`; `MindSpiderCommand.child_environment()` remains the final allowlist. Do not mutate `.env`.

- [ ] **Step 4: Run focused tests and confirm GREEN**

Run the Task 3 test command. Expected: all tests pass and no secret appears in captured argv/log text.

### Task 4: Add a Redacted Live-Acceptance Driver

**Files:**
- Create: `scripts/run_five_platform_acceptance.py`
- Create: `tests/test_five_platform_acceptance_driver.py`

- [ ] **Step 1: Write failing driver tests**

Use a fake service to test that the driver:

- creates one contract for `人工智能` and five platforms;
- starts with `max_notes_per_platform=1`, `allow_interactive_login=True`, `headless=False`, and `get_comments=False`;
- polls until all platforms are terminal or the overall deadline expires;
- queries evidence by the returned current `crawl_id` and `accepted=True`;
- marks a platform passed only with database-verified current-crawl evidence;
- redacts URLs/source identifiers to a short hash;
- never serializes password/cookie/token/profile values;
- cancels the exact crawl on timeout and reports cleanup truthfully.

- [ ] **Step 2: Run the driver tests and confirm RED**

```powershell
& 'C:\Users\admin\anaconda3\envs\bettafish\python.exe' -m pytest tests/test_five_platform_acceptance_driver.py -q
```

Expected: import failure because the driver does not exist.

- [ ] **Step 3: Implement the minimal driver**

The CLI accepts only operational inputs:

```text
--project-root
--env-file
--python-executable
--topic (default 人工智能)
--platform-timeout-sec (default 300)
--overall-timeout-sec (default 1800)
--output
```

It loads `.env` into an in-memory mapping, sets the four structured-crawl flags only in that mapping, keeps `ENABLE_STRUCTURED_INSIGHT_EVIDENCE=false`, and builds the service with the configured BettaFish Python executable. It must not rewrite `.env`, schema, feature flags, or browser profiles.

Output JSON contains timestamps, three IDs, aggregate state, five redacted platform results, evidence readback booleans, cleanup result, and command exit status. Default output goes under `.bettafish/acceptance/`, which is runtime state and must remain untracked.

- [ ] **Step 4: Run driver tests and confirm GREEN**

Run the Task 4 command. Expected: all tests pass.

### Task 5: Verify the Baseline and Run the Real Five-Platform Crawl

**Files:**
- Runtime artifact only: `.bettafish/acceptance/*.json`
- Runtime logs only: `.bettafish/crawl_logs/*`
- Runtime store only: `.bettafish/crawl_jobs.sqlite3`

- [ ] **Step 1: Confirm no old owned crawler process is active**

Use read-only process inspection filtered by the exact project/worktree path and `structured_entry.py`. Do not stop anything by process name. If an owned process is found, resolve its crawl ID from the process ledger before taking any cleanup action.

- [ ] **Step 2: Run the focused preflight suite**

```powershell
& 'C:\Users\admin\anaconda3\envs\bettafish\python.exe' -m pytest `
  tests/test_crawl_contracts.py `
  tests/test_platform_login.py `
  tests/test_mindspider_session_probe.py `
  tests/test_mindspider_background_executor.py `
  tests/test_mediacrawler_structured_cli.py `
  tests/test_mediacrawler_structured_entry.py `
  tests/test_mindspider_process_runner.py `
  tests/test_structured_crawl_runtime.py `
  tests/test_structured_evidence_integration.py `
  tests/test_windows_job_object.py -q
```

Expected: zero failures. Stop before real account use if this baseline fails.

- [ ] **Step 3: Run the live acceptance driver**

```powershell
& 'C:\Users\admin\anaconda3\envs\bettafish\python.exe' `
  scripts/run_five_platform_acceptance.py `
  --project-root 'E:\BETTAFISH_SSH_4090_RTC\.worktrees\structured-crawl-mcp' `
  --env-file 'E:\BETTAFISH_SSH_4090_RTC\.worktrees\structured-crawl-mcp\.env' `
  --python-executable 'C:\Users\admin\anaconda3\envs\bettafish\python.exe' `
  --topic '人工智能' `
  --platform-timeout-sec 300 `
  --overall-timeout-sec 1800
```

Expected: visible platform pages may open. Existing authenticated profiles continue without QR; only a confirmed unauthenticated platform displays interactive login. No comments or media are requested. Each platform stops after at most one persisted public content item.

- [ ] **Step 4: Handle interactive login without widening scope**

When a QR page appears, identify its platform and current crawl ID in the visible status. Wait only within that platform's deadline. Do not copy cookies or session storage, do not switch accounts, and do not increase limits after an empty result.

### Task 6: Verify Evidence, Cleanup, and Git Hygiene

**Files:**
- Read: `.bettafish/acceptance/*.json`
- Read: `.bettafish/crawl_jobs.sqlite3`
- Read: configured MySQL tables and `crawl_evidence_links`

- [ ] **Step 1: Verify current-crawl evidence**

For each platform, compare the status counts with `query_crawl_evidence(crawl_id, platform, accepted=True)`. Require `database_verified=True`, matching `crawl_id/contract_id`, a source URL in the database row, and no more than one persisted row for the acceptance window.

- [ ] **Step 2: Verify process ownership cleanup**

Read the process ledger for the exact crawl. Assert that no owned crawler/browser descendant remains. Confirm that borrowed Chrome processes present in the pre-run snapshot still exist unless the user closed them.

- [ ] **Step 3: Re-run the focused suite**

Run the Task 5 preflight command again. Expected: zero failures.

- [ ] **Step 4: Check repository hygiene**

```powershell
git status --short
git diff --check
git ls-files -- '.env*' '*cookie*' '*browser_data*' '*.sqlite*' '*.db' 'reports/**' 'logs/**' '.mcp_jobs/**' '.bettafish/**'
```

Expected: the acceptance artifact and runtime stores are untracked/ignored, no secrets or runtime products are newly staged, and only intended source/test/docs changes are present.

- [ ] **Step 5: Report exact acceptance status**

Report each platform separately as pass, empty, login failure, timeout, rate-limited, crawler failure, database failure, evidence-link failure, or cleanup failure. Do not call the five-platform item complete unless all five pass with fresh MySQL readback. Preserve `partial_success` when that is the real aggregate result.

Do not commit or merge in this task. The later Git-integration phase must inspect all pre-existing dirty changes, curate commits, rerun the full suite, and merge only after the remaining real fault/reboot/rollout acceptance work is complete.
