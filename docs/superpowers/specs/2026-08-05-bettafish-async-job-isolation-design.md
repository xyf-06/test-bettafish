# BettaFish Async Job Isolation Design

**Date:** 2026-08-05  
**Status:** Approved for planning  
**Scope:** `mcp_server/bettafish_async_jobs.py` and report-path publication by Query, Media, and Insight engines

## Problem

BettaFish async jobs can remain at `running` / `95%` after their worker has exited, and a job can expose a report created by a different concurrent job.

Two shared-state behaviors cause the failures:

1. The worker and `get_job_status()` both update the same job JSON through the same fixed `<job>.json.tmp` path. Concurrent `os.replace()` calls on Windows can fail with `WinError 5`. The terminal write currently sits outside the worker's exception handler, so a failed write leaves the last persisted state as `running`.
2. When an engine does not publish its report path, the async worker scans shared report directories and selects a newly created or globally newest file. Concurrent jobs can therefore claim each other's reports. The polling path then interprets any such report as progress and promotes the unrelated job to `finalizing` / `95%`.

## Goals

- A job has exactly one authoritative report path, supplied by the engine that created it.
- Polling is read-only and cannot race with worker state persistence.
- Every state-file replacement uses a private temporary file and bounded retry for transient Windows sharing errors.
- A terminal worker outcome is persisted reliably or reported with an actionable persistence error.
- A dead worker cannot be presented indefinitely as a healthy running job.
- Existing MCP response fields remain compatible.

## Non-Goals

- Redesigning engine research logic or report content.
- Moving all reports into per-job directories.
- Adding a database or external queue.
- Retrofitting ownership for old job records that never stored an explicit report path.

## Selected Approach

Use a single-writer state model with explicit report ownership.

The async worker is the only component that persists runtime transitions after job launch. `get_job_status()` reads the job record, log tails, and process liveness, but never writes the record. Progress observations that are not emitted by the worker are not persisted.

Each engine must set `last_report_path` when `_save_report()` succeeds. The subprocess protocol returns that exact path as `reported_report_path`. The async worker accepts a report only from this explicit field after validating it. It does not scan shared directories or fall back to the globally newest report for async jobs.

## Components

### Atomic State Writer

`_write_json()` serializes a complete payload to a unique temporary file in the job file's directory, flushes it, and atomically replaces the destination. Temporary names include process- and operation-specific entropy so concurrent calls never share a temporary path.

Replacement is retried a small, bounded number of times only for transient sharing/permission errors that Windows can raise while another process briefly holds the file. Retries use short backoff. The temporary file is cleaned up on success or failure. Non-transient errors are raised immediately.

The initial launcher write and worker writes may still occur close together, so unique temporary files and retry remain necessary even after polling becomes read-only.

### Worker State Owner

`run_job_from_file()` owns these transitions:

`queued -> running -> completed | failed`

Heartbeat, phase, detail, progress, report path, preview, and terminal error fields are written by this worker. The final transition is persisted through a dedicated terminal-write path with bounded retry and error logging. A persistence exception must not disappear outside all error handling.

### Read-Only Status Projection

`get_job_status()` returns the persisted payload plus requested log tails without calling `_write_json()` or modifying polling counters.

If the persisted state is non-terminal but the recorded worker PID is no longer alive, the response is projected as `failed` with `status_detail: worker_exited` and a synthetic error explaining that the worker exited before persisting a terminal state. This reconciliation is read-only, so repeated polling is deterministic and cannot create a write race. The stale on-disk record remains available for diagnosis.

Process-liveness checks must be conservative: an access-denied result means "unknown/alive," not dead. A worker is considered dead only when the platform check positively establishes that no such process exists.

### Explicit Report Ownership

Query, Media, and Insight agents expose the same contract:

- `last_report_path` starts as `None`.
- `_save_report()` sets it only after the report file has been written successfully.
- The path is normalized relative to the project root for the subprocess result protocol.
- Progress events may publish the same path, but progress events are not an ownership fallback.

Before accepting `reported_report_path`, the worker verifies that the resolved file exists and is contained by one of the configured report directories. Invalid, missing, or escaping paths fail the job with a clear report-path error. When `save_report` is false, absence of a report path is valid. When `save_report` is true, successful engine completion without an explicit valid path is treated as failure rather than guessed from shared output.

## Data Flow

1. The launcher creates the queued job record and starts the worker.
2. The worker records `running` and emits progress through its existing callback.
3. The engine writes its report and sets `last_report_path`.
4. The subprocess result returns that path to the worker.
5. The worker validates ownership and containment, then records `completed` with the exact report path and preview.
6. Status polling reads the record and logs only. If the worker is positively known to be dead while the record is non-terminal, the returned view is `failed / worker_exited`.

At no point does an async job select a report by directory recency.

## Error Handling

- Transient atomic-replace failures are retried and logged with the attempt count.
- Exhausted state-write retries raise a dedicated persistence error and retain stderr evidence.
- Engine exceptions and timeouts continue to produce terminal `failed` payloads.
- Missing or invalid explicit report paths fail only jobs that requested report saving.
- An unrelated report appearing in a shared directory has no effect on job progress or ownership.
- Partial or malformed JSON reads use the existing read error behavior; unique temporary files ensure readers never observe partially serialized destination files.

## Compatibility

Existing job identifiers, state values, MCP tool parameters, and response fields are retained. Internal polling-only fields such as `_last_observed_report_size` and `_stable_report_size_polls` are no longer updated or required. Directory scan helpers may remain for synchronous or listing features, but the async completion path must not call them.

Existing stale jobs are not rewritten. Polling them can surface `worker_exited` when their PID is positively known to be dead.

## Test Strategy

Regression tests are written before production changes and must first fail for the observed reasons.

1. Concurrent `_write_json()` calls leave valid JSON and do not raise due to a shared temporary path.
2. `get_job_status()` does not change job-file contents or modification time.
3. Two jobs running against shared report directories cannot claim each other's reports.
4. Query, Media, and Insight engines publish the exact path written by `_save_report()`.
5. A successful `save_report=True` run without an explicit path fails instead of scanning for the newest report.
6. A positively dead worker with a stale `running` record is returned as `failed / worker_exited`.
7. Transient final-state replacement failures are retried; retry exhaustion produces diagnostic evidence instead of a silent zombie state.
8. Existing async-job tests and focused engine tests remain green.

## Acceptance Criteria

- Repeated high-frequency polling cannot write a job record.
- Concurrent jobs never expose another job's report.
- No worker remains presented as `running / 95%` after its process is positively known to have exited.
- All terminal states and report paths are derived from the owning worker and engine, not report-directory timing.
- Focused regression tests and the existing relevant test suite pass on Windows.
