# Structured Crawl MCP Rollout and Rollback

## Safety boundary

Structured crawling is default-off. Enabling it never permits fallback to historical or
unscoped evidence. Runtime secrets, cookies, browser profiles, databases, logs, reports,
PID files, and job files remain outside Git.

## Feature flags

| Flag | Default | Owner | Scope | Metric dependency | Rollback | Removal condition |
|---|---|---|---|---|---|---|
| `ENABLE_STRUCTURED_CRAWL` | off | MCP runtime owner | Exposes executable structured crawl runtime | task creation/error rate | set off; reject new structured jobs | remove only after legacy task creation is retired |
| `ENABLE_DURABLE_CRAWL_STORE` | off | data/runtime owner | Requires transactional SQLite control plane | store write/recovery errors | set off together with `ENABLE_STRUCTURED_CRAWL`; do not downgrade to JSON state | remove after durable store is mandatory for one stable release |
| `ENABLE_OWNED_PROCESS_SUPERVISION` | off | platform/runtime owner | Enables identity-checked owned process cleanup | cleanup failures and owned descendants | set off together with `ENABLE_STRUCTURED_CRAWL`; preserve borrowed Chrome | remove after process supervision is mandatory for one stable release |
| `ENABLE_STRUCTURED_INSIGHT_EVIDENCE` | off | Insight/report owner | Publishes reports from accepted evidence only | evidence/link and report ownership errors | set off to keep crawl in evidence-only shadow operation | remove after structured report publication is stable for one release |

`STRUCTURED_CRAWL_SHADOW_MODE=true` always disables report publication while retaining
task, platform, database verification, and audit behavior. It is a rollout control, not
a legacy-evidence compatibility mode.

## Rollout sequence

1. Deploy with all four feature flags off. Confirm stdio and HTTP tool schemas remain equal.
2. Enable durable store and owned supervision in a test environment, then enable structured crawl.
3. Set `STRUCTURED_CRAWL_SHADOW_MODE=true`; exercise one platform at a time with authorized accounts.
4. Exercise all five platforms with independent login state and bounded limits.
5. Verify evidence links, rejected evidence, cancellation cleanup, and audit redaction.
6. Disable shadow mode and enable structured Insight evidence for a limited task cohort.
7. Expand per platform only while the thresholds below remain clear.

## Runtime threshold input

`STRUCTURED_CRAWL_METRICS_JSON` accepts a JSON object of already-aggregated local metrics.
The runtime computes deterministic actions before task creation, platform execution, and
report publication. Invalid JSON fails configuration explicitly.

| Metric | Threshold | Runtime action |
|---|---:|---|
| `contract_mismatch_count` | at least 1 | block report publication |
| `report_ownership_error_count` | at least 1 | block report publication |
| `no_evidence_report_count` | at least 1 | block report publication |
| `evidence_link_failure_rate` | greater than 2% | pause new structured tasks |
| `worker_lost_rate` | greater than 5% | pause new structured tasks and run recovery inspection |
| `platform_timeout_rate.<platform>` | greater than 30% | circuit-break only that platform |

The process safety thresholds that require an operator response are:

- Any attempt to terminate a non-owned process: disable forced cleanup and investigate.
- Two jobs with owned descendants remaining within 15 minutes: disable automatic forced cleanup.

## Rollback

1. Set `ENABLE_STRUCTURED_INSIGHT_EVIDENCE=false` to stop publication without deleting evidence.
2. Set `STRUCTURED_CRAWL_SHADOW_MODE=true` if crawls may continue for diagnosis.
3. Set `ENABLE_STRUCTURED_CRAWL=false` to reject new structured tasks.
4. Cancel only explicit crawl IDs. Verify PID, start time, fingerprint, and ownership before cleanup.
5. Do not terminate borrowed Chrome. Do not bulk-stop by process name.
6. Preserve control-plane and evidence-link databases for reconciliation and audit.
7. Do not route report generation to the legacy latest-report or unscoped database path.

## Acceptance ownership

- MCP runtime owner: stdio/HTTP parity, task identity, configuration, and audit.
- Platform owner: five-platform login, browser behavior, rate limits, and bounded crawling.
- Data owner: MySQL/PostgreSQL/SQLite evidence schema, link readback, and reconciliation.
- Insight owner: accepted-evidence-only input, numeric grounding, report metadata, and containment.
- Windows runtime owner: Job Object assignment, nested descendant cleanup, and borrowed preservation.

Real credentials, real MySQL/PostgreSQL, interactive browser login, network fault injection,
and machine reboot recovery require environment acceptance and must not be inferred from unit tests.
