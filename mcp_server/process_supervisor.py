"""Process ownership ledger and identity-safe crawl cancellation."""

from __future__ import annotations

import sqlite3
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


class PsutilProcessInspector:
    def __init__(self):
        try:
            import psutil
        except ImportError as exc:  # pragma: no cover - deployment dependency guard
            raise RuntimeError("psutil is required for structured process supervision") from exc
        self.psutil = psutil

    def inspect(self, pid: int):
        try:
            process = self.psutil.Process(int(pid))
            started_at = datetime.fromtimestamp(
                process.create_time(), timezone.utc
            ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            command = "\0".join(process.cmdline()).encode("utf-8", errors="replace")
            return ProcessIdentity(
                pid=int(pid),
                started_at=started_at,
                command_fingerprint=hashlib.sha256(command).hexdigest(),
                parent_pid=process.ppid(),
            )
        except (self.psutil.Error, OSError):
            return None


class PsutilTreeTerminator:
    def __init__(self):
        try:
            import psutil
        except ImportError as exc:  # pragma: no cover - deployment dependency guard
            raise RuntimeError("psutil is required for structured process supervision") from exc
        self.psutil = psutil

    def terminate_tree(self, pid: int) -> bool:
        try:
            parent = self.psutil.Process(int(pid))
            processes = parent.children(recursive=True) + [parent]
            for process in reversed(processes):
                process.terminate()
            _, alive = self.psutil.wait_procs(processes, timeout=10)
            for process in alive:
                process.kill()
            _, alive = self.psutil.wait_procs(alive, timeout=5)
            return not alive
        except self.psutil.NoSuchProcess:
            return True
        except (self.psutil.Error, OSError):
            return False


_OWNERSHIP = frozenset({"owned", "borrowed"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    started_at: str
    command_fingerprint: str
    parent_pid: int | None = None


class ProcessSupervisor:
    def __init__(self, connection_factory, *, inspector: Any, terminator: Any):
        self._connection_factory = connection_factory
        self.inspector = inspector
        self.terminator = terminator
        self._initialize()

    @classmethod
    def sqlite(cls, path: Path, *, inspector: Any, terminator: Any) -> "ProcessSupervisor":
        database_path = Path(path)
        database_path.parent.mkdir(parents=True, exist_ok=True)

        def connect():
            connection = sqlite3.connect(str(database_path), timeout=5.0)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout = 5000")
            return connection

        return cls(connect, inspector=inspector, terminator=terminator)

    def _initialize(self) -> None:
        with self._connection_factory() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS crawl_processes (
                    process_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    crawl_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    pid INTEGER NOT NULL,
                    parent_pid INTEGER,
                    started_at TEXT NOT NULL,
                    command_fingerprint TEXT NOT NULL,
                    ownership TEXT NOT NULL,
                    process_role TEXT NOT NULL,
                    cleanup_status TEXT NOT NULL DEFAULT 'registered',
                    registered_at TEXT NOT NULL,
                    cleaned_at TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_crawl_process_identity
                    ON crawl_processes(crawl_id, platform, pid, process_role);
                CREATE INDEX IF NOT EXISTS idx_crawl_process_cleanup
                    ON crawl_processes(crawl_id, cleanup_status);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(crawl_processes)").fetchall()
            }
            if "parent_pid" not in columns:
                connection.execute("ALTER TABLE crawl_processes ADD COLUMN parent_pid INTEGER")

    def register(
        self,
        crawl_id: str,
        platform: str,
        identity: ProcessIdentity,
        ownership: str,
        process_role: str,
    ) -> Dict[str, Any]:
        ownership = str(ownership or "")
        if ownership not in _OWNERSHIP:
            raise ValueError(f"Unsupported process ownership: {ownership}")
        if int(identity.pid) <= 0:
            raise ValueError("pid must be positive")
        with self._connection_factory() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO crawl_processes
                   (crawl_id, platform, pid, parent_pid, started_at, command_fingerprint,
                    ownership, process_role, registered_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    crawl_id,
                    platform,
                    int(identity.pid),
                    identity.parent_pid,
                    identity.started_at,
                    identity.command_fingerprint,
                    ownership,
                    process_role,
                    _now_iso(),
                ),
            )
        return next(
            row
            for row in self.list_processes(crawl_id)
            if row["platform"] == platform
            and row["pid"] == int(identity.pid)
            and row["process_role"] == process_role
        )

    def list_processes(self, crawl_id: str) -> List[Dict[str, Any]]:
        with self._connection_factory() as connection:
            rows = connection.execute(
                """SELECT * FROM crawl_processes WHERE crawl_id = ?
                   ORDER BY process_id""",
                (crawl_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_exited(self, crawl_id: str, platform: str, pid: int) -> bool:
        with self._connection_factory() as connection:
            cursor = connection.execute(
                """UPDATE crawl_processes
                   SET cleanup_status = 'exited', cleaned_at = ?
                   WHERE crawl_id = ? AND platform = ? AND pid = ?
                     AND ownership = 'owned' AND cleanup_status = 'registered'""",
                (_now_iso(), str(crawl_id), str(platform), int(pid)),
            )
        return cursor.rowcount == 1

    def verify_crawl_exited(self, crawl_id: str) -> Dict[str, Any]:
        rows = [
            row
            for row in self.list_processes(crawl_id)
            if row["ownership"] == "owned"
        ]
        exited_count = 0
        live_count = 0
        unverified_count = 0
        for row in rows:
            actual = self.inspector.inspect(int(row["pid"]))
            if self._identity_matches(row, actual):
                live_count += 1
            elif row["cleanup_status"] in {"exited", "terminated"}:
                exited_count += 1
            else:
                unverified_count += 1
        return {
            "owned_count": len(rows),
            "exited_count": exited_count,
            "live_count": live_count,
            "unverified_count": unverified_count,
            "all_exited": live_count == 0 and unverified_count == 0,
        }

    def cancel_crawl(self, crawl_id: str) -> Dict[str, List[int]]:
        result = {"terminated": [], "borrowed": [], "mismatched": [], "failed": []}
        rows = [
            row
            for row in self.list_processes(crawl_id)
            if row["cleanup_status"] == "registered"
        ]
        for row in rows:
            pid = int(row["pid"])
            if row["ownership"] == "borrowed":
                result["borrowed"].append(pid)
                self._set_cleanup_status(row["process_id"], "borrowed_preserved")
                continue
            actual = self.inspector.inspect(pid)
            if not self._identity_matches(row, actual):
                result["mismatched"].append(pid)
                self._set_cleanup_status(row["process_id"], "identity_mismatch")
                continue
            if self.terminator.terminate_tree(pid):
                result["terminated"].append(pid)
                self._set_cleanup_status(row["process_id"], "terminated")
            else:
                result["failed"].append(pid)
                self._set_cleanup_status(row["process_id"], "failed")
        return result

    @staticmethod
    def _identity_matches(row: Dict[str, Any], actual: Any) -> bool:
        return bool(
            actual
            and int(actual.pid) == int(row["pid"])
            and actual.started_at == row["started_at"]
            and actual.command_fingerprint == row["command_fingerprint"]
        )

    def _set_cleanup_status(self, process_id: int, status: str) -> None:
        with self._connection_factory() as connection:
            connection.execute(
                """UPDATE crawl_processes
                   SET cleanup_status = ?, cleaned_at = ? WHERE process_id = ?""",
                (status, _now_iso(), int(process_id)),
            )
