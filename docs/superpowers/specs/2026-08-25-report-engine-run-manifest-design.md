# ReportEngine Run Manifest Coordination Design

## Goal

Bind final-report generation to the exact `run_id` completed artifacts from Insight, Media, and Query, so ReportEngine cannot consume stale or cross-run files.

## Current Failure

The three analysis engines write independent manifests under `.bettafish/runs/<run_id>/`, but ReportEngine decides readiness from flat-directory Markdown counts and loads each directory's most recently modified file. A previous run can therefore unlock a new run and feed unrelated reports into final generation.

## Shared State Contract

`RunManifestStore` remains the single manifest implementation. It accepts `report` as an engine name without changing schema version 1. Each run owns independent files:

```text
.bettafish/runs/<run_id>/
  insight.json
  media.json
  query.json
  report.json
```

Insight, Media, and Query remain the sole writers of their manifests. ReportEngine reads and validates those manifests, then writes only `report.json`.

## Readiness

ReportEngine readiness requires all three dependency manifests to:

- exist under the requested `run_id`;
- contain the exact requested query;
- have `status == completed`;
- reference bounded report files inside their configured output directories;
- match their stored SHA-256 content digests.

`running` means waiting. A dependency `failed` produces a terminal dependency failure. Missing manifests are waiting until the configured timeout is exceeded. File counts and directory modification order never influence readiness.

## Report Task Lifecycle

`POST /api/report/generate` requires `run_id` for the manifest protocol. It creates `report.json` as `running` before the background model call. Repeated requests for the same completed or running run are idempotent and do not call the model again. On success it marks `report.json` completed with the final HTML path, ReportEngine state path, digest, and one completed unit. On failure it marks `report.json` failed with a stable error code.

ReportEngine process memory may cache active task objects for progress and HTML responses, but persisted manifest state is authoritative after refresh or restart.

## Forum Policy

Forum is optional because it currently has no run-scoped execution or manifest. Automatic generation must not read the global `logs/forum.log`; that file may belong to another topic. The report input uses an empty forum context until a future Forum manifest or run-scoped snapshot exists.

## API And Frontend

`GET /api/report/status?run_id=...&query=...` reports dependency and report-manifest state for that run only. Legacy status without `run_id` remains temporarily available for compatibility diagnostics but returns `engines_ready=false` and cannot auto-trigger generation.

The main page passes the current `run_id` and query to status and generation calls. Auto-generation occurs only when the exact run is ready. A report task ID is the `run_id`, which prevents timestamp collisions and simplifies restoration.

## Failure And Timeout Policy

The initial rollout is fail-closed: all three engines are required and partial final reports are disabled. The status payload distinguishes `waiting`, `dependency_failed`, `ready`, `report_running`, `report_completed`, and `report_failed`. Waiting does not cancel or alter any analysis engine. A configurable readiness timeout changes prolonged waiting to `dependency_timeout`; it never substitutes old files.

## Migration

The legacy endpoints remain callable during tests, but the frontend never uses their file-count readiness. After manifest-path tests and browser-flow regression pass, `FileCountBaseline`, `get_latest_files()`, and `logs/report_baseline.json` are removed from production readiness and loading paths. Historical reports remain accessible only through explicit file selection, not automatic generation.

## Verification

Tests cover exact-run readiness, digest and path rejection, running/failed dependencies, idempotent report manifests, refresh recovery, optional Forum behavior, frontend `run_id` propagation, and absence of file-count/latest-file production calls.
