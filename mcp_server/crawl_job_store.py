"""Transactional local control-plane storage for structured crawl jobs."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from InsightEngine.utils.query_contract import QueryContract

from .platform_status import aggregate_crawl_status, transition_platform_state


class OutOfOrderEvent(ValueError):
    pass


_COUNT_FIELDS = frozenset(
    {
        "matched_count",
        "fetched_count",
        "persisted_count",
        "linked_count",
        "accepted_count",
        "rejected_count",
        "duplicate_count",
        "retry_count",
    }
)
_TEXT_FIELDS = frozenset(
    {
        "login_state",
        "error_code",
        "error_message",
        "heartbeat_at",
        "fetch_state",
        "fetch_source",
        "response_class",
        "probe_reason",
        "last_successful_fetch_at",
    }
)
_BOOLEAN_FIELDS = frozenset({"verification_required"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class CrawlJobStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS crawl_runs (
                    crawl_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    contract_id TEXT NOT NULL,
                    contract_version INTEGER NOT NULL,
                    contract_json TEXT NOT NULL,
                    cancellation_requested INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS crawl_platform_runs (
                    crawl_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    state TEXT NOT NULL,
                    login_state TEXT NOT NULL DEFAULT 'unknown',
                    fetch_state TEXT NOT NULL DEFAULT 'queued',
                    fetch_source TEXT NOT NULL DEFAULT 'none',
                    response_class TEXT,
                    probe_reason TEXT,
                    last_successful_fetch_at TEXT,
                    verification_required INTEGER NOT NULL DEFAULT 0,
                    matched_count INTEGER NOT NULL DEFAULT 0,
                    fetched_count INTEGER NOT NULL DEFAULT 0,
                    persisted_count INTEGER NOT NULL DEFAULT 0,
                    linked_count INTEGER NOT NULL DEFAULT 0,
                    accepted_count INTEGER NOT NULL DEFAULT 0,
                    rejected_count INTEGER NOT NULL DEFAULT 0,
                    duplicate_count INTEGER NOT NULL DEFAULT 0,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    error_code TEXT,
                    error_message TEXT,
                    heartbeat_at TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (crawl_id, platform),
                    FOREIGN KEY (crawl_id) REFERENCES crawl_runs(crawl_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS crawl_events (
                    event_id TEXT PRIMARY KEY,
                    crawl_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    UNIQUE (crawl_id, platform, sequence),
                    FOREIGN KEY (crawl_id, platform)
                        REFERENCES crawl_platform_runs(crawl_id, platform) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_crawl_events_job
                    ON crawl_events(crawl_id, platform, sequence);
                CREATE TABLE IF NOT EXISTS crawl_report_bindings (
                    crawl_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    contract_id TEXT NOT NULL,
                    report_path TEXT NOT NULL UNIQUE,
                    evidence_ids_json TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    FOREIGN KEY (crawl_id) REFERENCES crawl_runs(crawl_id) ON DELETE CASCADE
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(crawl_runs)").fetchall()
            }
            if "job_id" not in columns:
                connection.execute("ALTER TABLE crawl_runs ADD COLUMN job_id TEXT")
                connection.execute(
                    "UPDATE crawl_runs SET job_id = 'job_legacy_' || crawl_id WHERE job_id IS NULL"
                )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_crawl_runs_job_id ON crawl_runs(job_id)"
            )
            platform_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(crawl_platform_runs)").fetchall()
            }
            if "retry_count" not in platform_columns:
                connection.execute(
                    "ALTER TABLE crawl_platform_runs ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0"
                )
            migrations = {
                "fetch_state": "TEXT NOT NULL DEFAULT 'queued'",
                "fetch_source": "TEXT NOT NULL DEFAULT 'none'",
                "response_class": "TEXT",
                "probe_reason": "TEXT",
                "last_successful_fetch_at": "TEXT",
                "verification_required": "INTEGER NOT NULL DEFAULT 0",
            }
            for column, definition in migrations.items():
                if column not in platform_columns:
                    connection.execute(
                        f"ALTER TABLE crawl_platform_runs ADD COLUMN {column} {definition}"
                    )

    def create_crawl(
        self,
        contract: QueryContract,
        *,
        crawl_id: Optional[str] = None,
        job_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        crawl_id = crawl_id or f"crawl_{uuid.uuid4().hex}"
        job_id = job_id or f"job_{uuid.uuid4().hex}"
        now = _now_iso()
        contract_json = json.dumps(contract.semantic_payload(), ensure_ascii=False, sort_keys=True)
        platforms = sorted(set(contract.platforms))
        if not platforms:
            raise ValueError("QueryContract must select at least one platform")
        with self._transaction() as connection:
            connection.execute(
                """INSERT INTO crawl_runs
                   (crawl_id, job_id, contract_id, contract_version, contract_json,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    crawl_id,
                    job_id,
                    contract.contract_id,
                    contract.contract_version,
                    contract_json,
                    now,
                    now,
                ),
            )
            connection.executemany(
                """INSERT INTO crawl_platform_runs
                   (crawl_id, platform, state, updated_at) VALUES (?, ?, 'queued', ?)""",
                ((crawl_id, platform, now) for platform in platforms),
            )
        return self.get_crawl(crawl_id)

    def append_event(
        self,
        crawl_id: str,
        platform: str,
        *,
        event_id: str,
        sequence: int,
        event_type: str,
        payload: Dict[str, Any],
        occurred_at: Optional[str] = None,
    ) -> bool:
        return self.apply_event(
            crawl_id,
            platform,
            event_id=event_id,
            sequence=sequence,
            event_type=event_type,
            payload=payload,
            occurred_at=occurred_at,
            apply_payload=False,
        )

    def apply_event(
        self,
        crawl_id: str,
        platform: str,
        *,
        event_id: str,
        sequence: int,
        event_type: str,
        payload: Dict[str, Any],
        occurred_at: Optional[str] = None,
        apply_payload: bool = True,
    ) -> bool:
        with self._transaction() as connection:
            if connection.execute(
                "SELECT 1 FROM crawl_events WHERE event_id = ?", (event_id,)
            ).fetchone():
                return False
            row = connection.execute(
                """SELECT MAX(sequence) AS sequence FROM crawl_events
                   WHERE crawl_id = ? AND platform = ?""",
                (crawl_id, platform),
            ).fetchone()
            latest = row["sequence"] if row else None
            expected = 1 if latest is None else int(latest) + 1
            if int(sequence) != expected:
                raise OutOfOrderEvent(
                    f"Event sequence {sequence} does not follow {latest} for {crawl_id}/{platform}"
                )
            now = _now_iso()
            connection.execute(
                """INSERT INTO crawl_events
                   (event_id, crawl_id, platform, sequence, event_type, payload_json,
                    occurred_at, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event_id,
                    crawl_id,
                    platform,
                    int(sequence),
                    event_type,
                    json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                    occurred_at or now,
                    now,
                ),
            )
            if apply_payload:
                changes = {
                    key: value
                    for key, value in (payload or {}).items()
                    if key in _COUNT_FIELDS
                    or key in _TEXT_FIELDS
                    or key in _BOOLEAN_FIELDS
                    or key == "state"
                }
                self._apply_platform_changes(connection, crawl_id, platform, changes)
        return True

    def update_platform(self, crawl_id: str, platform: str, **changes: Any) -> Dict[str, Any]:
        unknown = set(changes) - _COUNT_FIELDS - _TEXT_FIELDS - _BOOLEAN_FIELDS - {"state"}
        if unknown:
            raise ValueError(f"Unsupported platform fields: {sorted(unknown)}")
        with self._transaction() as connection:
            self._apply_platform_changes(connection, crawl_id, platform, changes)
        return self.get_crawl(crawl_id)

    def _apply_platform_changes(
        self,
        connection: sqlite3.Connection,
        crawl_id: str,
        platform: str,
        changes: Dict[str, Any],
    ) -> None:
        if not changes:
            return
        current = connection.execute(
            "SELECT * FROM crawl_platform_runs WHERE crawl_id = ? AND platform = ?",
            (crawl_id, platform),
        ).fetchone()
        if current is None:
            raise KeyError(f"Unknown crawl platform: {crawl_id}/{platform}")
        changes = dict(changes)
        if "state" in changes:
            changes["state"] = transition_platform_state(current["state"], changes["state"])
        assignments: List[str] = []
        values: List[Any] = []
        for field, value in changes.items():
            if field in _COUNT_FIELDS:
                value = max(0, int(value))
            elif field in _BOOLEAN_FIELDS:
                value = int(bool(value))
            assignments.append(f"{field} = ?")
            values.append(value)
        now = _now_iso()
        assignments.append("updated_at = ?")
        values.append(now)
        values.extend((crawl_id, platform))
        connection.execute(
            f"UPDATE crawl_platform_runs SET {', '.join(assignments)} "
            "WHERE crawl_id = ? AND platform = ?",
            values,
        )
        connection.execute(
            "UPDATE crawl_runs SET updated_at = ? WHERE crawl_id = ?",
            (now, crawl_id),
        )

    def get_crawl(
        self,
        crawl_id: str,
        *,
        stale_after_sec: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        connection = self._connect()
        try:
            run = connection.execute(
                "SELECT * FROM crawl_runs WHERE crawl_id = ?", (crawl_id,)
            ).fetchone()
            if run is None:
                raise KeyError(f"Unknown crawl: {crawl_id}")
            platform_rows = connection.execute(
                """SELECT * FROM crawl_platform_runs WHERE crawl_id = ?
                   ORDER BY platform""",
                (crawl_id,),
            ).fetchall()
        finally:
            connection.close()
        platforms = [dict(row) for row in platform_rows]
        if stale_after_sec is not None:
            reference = now or datetime.now(timezone.utc)
            for row in platforms:
                heartbeat = _parse_iso(row.get("heartbeat_at"))
                if heartbeat is None or row["state"] in {
                    "completed", "empty", "failed", "timed_out", "cancelled"
                }:
                    continue
                age = max(0, int((reference - heartbeat).total_seconds()))
                row["heartbeat_age_sec"] = age
                if age > int(stale_after_sec):
                    row["stored_state"] = row["state"]
                    row["state"] = "stale"
        result = {
            "job_id": run["job_id"],
            "crawl_id": run["crawl_id"],
            "contract_id": run["contract_id"],
            "contract_version": run["contract_version"],
            "status": aggregate_crawl_status(platforms),
            "cancellation_requested": bool(run["cancellation_requested"]),
            "created_at": run["created_at"],
            "updated_at": run["updated_at"],
            "platforms": platforms,
        }
        binding = self.get_report_binding(crawl_id)
        if binding is not None:
            result["report_binding"] = binding
        return result

    def list_crawl_ids(self) -> List[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT crawl_id FROM crawl_runs ORDER BY created_at, crawl_id"
            ).fetchall()
        return [str(row["crawl_id"]) for row in rows]

    def bind_report(
        self,
        crawl_id: str,
        *,
        job_id: str,
        contract_id: str,
        report_path: str,
        evidence_ids: List[str],
        generated_at: str,
    ) -> Dict[str, Any]:
        with self._transaction() as connection:
            run = connection.execute(
                "SELECT job_id, contract_id FROM crawl_runs WHERE crawl_id = ?",
                (crawl_id,),
            ).fetchone()
            if run is None:
                raise KeyError(f"Unknown crawl: {crawl_id}")
            if run["job_id"] != job_id or run["contract_id"] != contract_id:
                raise ValueError(f"Report ownership does not match {crawl_id}")
            connection.execute(
                """INSERT INTO crawl_report_bindings
                   (crawl_id, job_id, contract_id, report_path, evidence_ids_json, generated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(crawl_id) DO UPDATE SET
                     job_id=excluded.job_id,
                     contract_id=excluded.contract_id,
                     report_path=excluded.report_path,
                     evidence_ids_json=excluded.evidence_ids_json,
                     generated_at=excluded.generated_at""",
                (
                    crawl_id,
                    job_id,
                    contract_id,
                    report_path,
                    json.dumps(list(evidence_ids), ensure_ascii=False),
                    generated_at,
                ),
            )
        binding = self.get_report_binding(crawl_id)
        if binding is None:
            raise RuntimeError("Report binding could not be read after write")
        return binding

    def get_report_binding(self, crawl_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM crawl_report_bindings WHERE crawl_id = ?", (crawl_id,)
            ).fetchone()
        if row is None:
            return None
        binding = dict(row)
        binding["evidence_ids"] = json.loads(binding.pop("evidence_ids_json"))
        return binding

    def request_cancellation(self, crawl_id: str) -> bool:
        """Persist cancellation intent and report whether this call changed it."""

        with self._transaction() as connection:
            row = connection.execute(
                "SELECT cancellation_requested FROM crawl_runs WHERE crawl_id = ?",
                (crawl_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown crawl: {crawl_id}")
            if bool(row["cancellation_requested"]):
                return False
            connection.execute(
                """UPDATE crawl_runs
                   SET cancellation_requested = 1, updated_at = ?
                   WHERE crawl_id = ?""",
                (_now_iso(), crawl_id),
            )
        return True

    def list_events(self, crawl_id: str) -> List[Dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                """SELECT * FROM crawl_events WHERE crawl_id = ?
                   ORDER BY platform, sequence""",
                (crawl_id,),
            ).fetchall()
        finally:
            connection.close()
        result = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item.pop("payload_json"))
            result.append(item)
        return result


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

