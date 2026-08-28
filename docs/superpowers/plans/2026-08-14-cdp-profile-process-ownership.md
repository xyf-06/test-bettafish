# CDP Profile Process Ownership Implementation Plan

> **For agentic workers:** Execute this plan task-by-task with test-first checkpoints.

**Goal:** Make each MediaCrawler CDP profile single-owner and ensure stale owned Chrome processes cannot lock the next run into a silent standard-browser fallback.

**Architecture:** `BrowserLauncher` will identify processes by the exact project `--user-data-dir` and CDP flag, terminate only those owned processes, and hold a cross-process profile lock for the lifetime of a CDP manager. A profile occupied by a non-CDP process raises an explicit `CDPProfileBusyError`; platform crawlers preserve generic CDP fallback but never downgrade this ownership error.

**Tech Stack:** Python 3.10+, `psutil`, Playwright CDP, pytest.

---

### Task 1: Add regression tests for ownership and fallback behavior

**Files:**
- Modify: `tests/test_mediacrawler_cleanup.py`

- [ ] Add tests for an exited `Popen` parent whose matching CDP Chrome process still requires cleanup.
- [ ] Add tests proving a non-CDP process using the exact profile is reported busy and is not terminated.
- [ ] Add a cross-process profile-lock test.
- [ ] Add parameterized tests proving all seven platform crawlers re-raise `CDPProfileBusyError` instead of launching standard mode.
- [ ] Run the new tests and confirm they fail against the current implementation.

### Task 2: Implement safe profile discovery, cleanup, and locking

**Files:**
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/tools/browser_launcher.py`
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/tools/cdp_browser.py`

- [ ] Add exact command-line matching for project `--user-data-dir` plus `--remote-debugging-port`.
- [ ] Add targeted Windows process-tree termination using matching root PIDs; preserve ordinary Chrome processes.
- [ ] Run profile preflight before selecting a port: terminate stale owned CDP trees, reject non-CDP profile owners, and wait for the profile to become free.
- [ ] Hold a platform profile lock from CDP launch through manager cleanup and release it on every failure path.
- [ ] Make cleanup inspect the profile after `Popen` exits instead of returning early.
- [ ] Carry the resolved profile path through `CDPBrowserManager` and expose a clear `CDPProfileBusyError` message.

### Task 3: Preserve explicit ownership errors at platform boundaries

**Files:**
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/bilibili/core.py`
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/douyin/core.py`
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/kuaishou/core.py`
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/tieba/core.py`
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/weibo/core.py`
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/xhs/core.py`
- Modify: `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/zhihu/core.py`

- [ ] Re-raise `CDPProfileBusyError` after cleaning the failed manager.
- [ ] Keep existing generic-CDP fallback tests unchanged.
- [ ] Verify the resulting error reaches the parent process as a profile-busy diagnostic rather than “unknown error”.

### Task 4: Verify the focused regression surface

**Files:**
- Test: `tests/test_mediacrawler_cleanup.py`

- [ ] Run the focused pytest file with the `mindspider` interpreter.
- [ ] Run `compileall` for modified Python files.
- [ ] Run `git diff --check` on modified files.
- [ ] Confirm no ordinary Chrome process is targeted by the matching logic.
