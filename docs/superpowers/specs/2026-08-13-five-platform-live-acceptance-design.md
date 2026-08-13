# Five-Platform Live Acceptance Design

## Goal

Validate the structured crawl path against real authenticated sessions for Weibo,
Zhihu, Bilibili, Xiaohongshu, and Douyin. The acceptance run uses the fixed topic
`人工智能` and persists at most one public content item per platform.

This phase validates login detection, bounded crawling, database persistence, evidence
linking, and per-platform isolation. It does not publish an Insight report and does not
cover PostgreSQL, fault injection, Windows reboot recovery, production rollout, or Git
integration.

## Safety Boundary

- Read public content only.
- Persist at most one content item per platform.
- Do not comment, like, follow, upload, or download media.
- Do not inspect or export cookies, passwords, browser storage, or profile contents.
- Use an existing authenticated session when the platform probe returns
  `authenticated`.
- Enter interactive QR/profile login only when the probe returns `unauthenticated`.
- Retry `indeterminate` login results a bounded number of times, then fail only that
  platform.
- Terminate only processes registered as owned by this acceptance crawl. Never
  terminate a borrowed user Chrome process.
- Keep runtime databases, profiles, logs, reports, PID files, and `.mcp_jobs` out of Git.

## Input Contract

Create one immutable `QueryContract` at the entry point with:

- `topic`: `人工智能`
- `platforms`: `wb`, `zhihu`, `bili`, `xhs`, `dy`
- aliases and facets produced by the existing contract normalizer
- the acceptance run's explicit time window

The resulting `contract_id` must remain unchanged through MCP, worker execution,
MindSpider, evidence linking, and status queries. The crawl must also preserve one
`job_id` and one `crawl_id` across the same path.

## Execution Flow

1. Verify the isolated worktree branch and record a pre-run process snapshot without
   exposing command lines that may contain secrets.
2. Verify database connectivity and required content/evidence tables without changing
   credentials or schema.
3. Start one structured crawl containing the five target platforms and a server-enforced
   per-platform item limit of one.
4. Run the login probe independently for each platform.
5. Continue authenticated platforms immediately. Queue interactive login serially for
   platforms that are explicitly unauthenticated.
6. Apply an independent timeout to each platform so one waiting or failing platform
   cannot block the others.
7. Persist content and its evidence link, then read both back before emitting
   `database_verified`.
8. Query accepted evidence by the current `crawl_id`; never fall back to historical
   rows or a previous report.
9. Cancel or clean up only owned processes after completion or timeout, and verify that
   borrowed browser processes remain running.

## Per-Platform Result

Record the following fields for every platform:

- login probe result and whether interactive login was used
- terminal platform state and normalized error code
- `matched_count`
- `fetched_count`
- `persisted_count`
- `linked_count`
- `accepted_count`
- `rejected_count`
- `duplicate_count`
- redacted source identifier or evidence identifier proving database readback
- process cleanup result

Do not include cookie values, authorization headers, passwords, raw browser profile
paths, or database credentials in the acceptance record.

## Success Rules

A platform passes only when all of the following are true:

- its login state is authenticated;
- no more than one public content item was persisted;
- the persisted item was read back from the configured content database;
- an evidence link owned by the current `crawl_id` and `contract_id` was read back;
- the accepted evidence query returns only current-crawl records;
- cleanup leaves no owned descendant process and does not stop borrowed Chrome.

An empty search, login timeout, rate limit, database failure, or missing evidence link is
a platform failure with its real error code. It must not be reported as successful
evidence collection.

The aggregate result may be `partial_success` when at least one platform passes and the
remaining platforms terminate as empty, failed, or timed out. Aggregate completion does
not replace the five per-platform pass/fail decisions.

## Evidence Artifact

Write a redacted acceptance summary outside tracked source files. It must include:

- run start and finish timestamps;
- `job_id`, `crawl_id`, and `contract_id`;
- the five per-platform results;
- database readback confirmation;
- owned/borrowed process cleanup confirmation;
- the aggregate crawl state;
- exact verification commands and exit codes.

Raw runtime logs remain diagnostic artifacts and are not sufficient acceptance evidence.

## Error Handling

- `unauthenticated`: request interactive login for that platform only.
- `indeterminate`: bounded retry, then `LOGIN_INDETERMINATE`.
- login timeout: `INTERACTIVE_LOGIN_TIMEOUT`.
- platform deadline: `PLATFORM_TIMEOUT`.
- rate limit: `PLATFORM_RATE_LIMITED`.
- content write failure: `DATABASE_WRITE_FAILED`.
- evidence link failure: `EVIDENCE_LINK_FAILED`.
- no accepted evidence: `NO_RELEVANT_EVIDENCE`.
- owned-process cleanup failure: `PROCESS_CLEANUP_FAILED`.

Failures remain isolated to their platform unless contract identity, evidence ownership,
or report ownership is violated. A contract mismatch stops the structured crawl path.

## Verification

Before the live run, execute the focused login, platform isolation, limit, evidence, and
process-supervision tests. After the live run, repeat those tests and inspect the current
crawl through `get_crawl_status` and `query_crawl_evidence`.

Acceptance requires fresh evidence from the live run. Unit tests, direct website
connectivity, an open logged-in page, or historical database rows cannot substitute for
the required current-crawl database readback.
