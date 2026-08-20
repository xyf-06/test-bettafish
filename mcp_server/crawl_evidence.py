"""Evidence links stored alongside MindSpider content data."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .crawl_job_store import CrawlJobStore


class SourceContentNotFound(LookupError):
    pass


class EvidenceOwnershipError(ValueError):
    pass


@dataclass(frozen=True)
class EvidenceLink:
    crawl_id: str
    contract_id: str
    platform: str
    content_type: str
    source_id: str
    requested_keyword: str
    fetched_at: str
    relevance_score: float
    accepted: bool
    rejection_reason: Optional[str] = None
    fetch_source: str = "api"
    job_id: str = ""
    query_keyword: str = ""
    source_url: str = ""


@dataclass(frozen=True)
class _SourceSpec:
    table: str
    id_column: str
    title_expression: str
    content_expression: str
    url_expression: str
    keyword_column: str = "source_keyword"
    fetched_column: str = "last_modify_ts"


_CONTENT_SOURCES = {
    ("wb", "content"): _SourceSpec(
        "weibo_note", "note_id", "''", "content", "note_url"
    ),
    ("zhihu", "content"): _SourceSpec(
        "zhihu_content",
        "content_id",
        "COALESCE(title, '')",
        "COALESCE(content_text, '')",
        "content_url",
    ),
    ("bili", "content"): _SourceSpec(
        "bilibili_video",
        "video_id",
        "COALESCE(title, '')",
        "COALESCE(desc, '')",
        "video_url",
    ),
    ("xhs", "content"): _SourceSpec(
        "xhs_note",
        "note_id",
        "COALESCE(title, '')",
        "COALESCE(desc, '')",
        "note_url",
    ),
    ("dy", "content"): _SourceSpec(
        "douyin_aweme",
        "aweme_id",
        "COALESCE(title, '')",
        "COALESCE(desc, '')",
        "aweme_url",
    ),
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class CrawlEvidenceRepository:
    def __init__(self, connection_factory):
        self._connection_factory = connection_factory

    @classmethod
    def sqlite(cls, path: Path) -> "CrawlEvidenceRepository":
        database_path = Path(path)

        def connect():
            connection = sqlite3.connect(str(database_path), timeout=5.0)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout = 5000")
            return connection

        return cls(connect)

    def initialize_schema(self) -> None:
        with self._connection_factory() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS crawl_evidence_links (
                    evidence_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    crawl_id TEXT NOT NULL,
                    contract_id TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    requested_keyword TEXT NOT NULL,
                    query_keyword TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    relevance_score REAL NOT NULL,
                    accepted INTEGER NOT NULL,
                    fetch_source TEXT NOT NULL DEFAULT 'api',
                    rejection_reason TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_crawl_evidence_source_keyword
                    ON crawl_evidence_links
                    (crawl_id, platform, content_type, source_id, requested_keyword);
                CREATE INDEX IF NOT EXISTS idx_crawl_evidence_accepted
                    ON crawl_evidence_links(crawl_id, accepted);
                CREATE INDEX IF NOT EXISTS idx_crawl_evidence_source
                    ON crawl_evidence_links(platform, content_type, source_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_evidence_contract
                    ON crawl_evidence_links(contract_id, crawl_id);
                """
            )
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(crawl_evidence_links)"
                ).fetchall()
            }
            migrations = {
                "job_id": "TEXT NOT NULL DEFAULT ''",
                "query_keyword": "TEXT NOT NULL DEFAULT ''",
                "fetch_source": "TEXT NOT NULL DEFAULT 'api'",
                "source_url": "TEXT NOT NULL DEFAULT ''",
            }
            for column, definition in migrations.items():
                if column not in columns:
                    connection.execute(
                        f"ALTER TABLE crawl_evidence_links ADD COLUMN {column} {definition}"
                    )

    def link_for_job(self, store: CrawlJobStore, link: EvidenceLink) -> Dict[str, Any]:
        snapshot = store.get_crawl(link.crawl_id)
        platforms = {row["platform"] for row in snapshot["platforms"]}
        if snapshot["contract_id"] != link.contract_id:
            raise EvidenceOwnershipError(
                f"Contract mismatch for {link.crawl_id}: {link.contract_id}"
            )
        if link.platform not in platforms:
            raise EvidenceOwnershipError(
                f"Platform {link.platform} does not belong to {link.crawl_id}"
            )
        return self.link_existing(
            replace(
                link,
                job_id=snapshot["job_id"],
                query_keyword=link.query_keyword or link.requested_keyword,
            )
        )

    def link_existing(self, link: EvidenceLink) -> Dict[str, Any]:
        job_id = str(link.job_id or f"job_legacy_{link.crawl_id}").strip()
        spec = self._source_spec(link.platform, link.content_type)
        connection = self._connection_factory()
        try:
            connection.execute("BEGIN IMMEDIATE")
            source = self._read_source(connection, spec, link.source_id)
            if source is None:
                raise SourceContentNotFound(
                    f"Unknown source content: {link.platform}/{link.content_type}/{link.source_id}"
                )
            source_url = str(link.source_url or source["source_url"] or "").strip()
            if link.accepted and not source_url:
                raise EvidenceOwnershipError("Accepted evidence requires a source URL")
            query_keyword = str(link.query_keyword or link.requested_keyword or "").strip()
            if not query_keyword:
                raise EvidenceOwnershipError("Evidence query_keyword is required")
            evidence_id = f"evidence_{uuid.uuid4().hex}"
            connection.execute(
                """INSERT OR IGNORE INTO crawl_evidence_links
                   (evidence_id, job_id, crawl_id, contract_id, platform, content_type,
                    source_id, requested_keyword, query_keyword, fetched_at, source_url,
                    relevance_score, accepted, fetch_source, rejection_reason, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    evidence_id,
                    job_id,
                    link.crawl_id,
                    link.contract_id,
                    link.platform,
                    link.content_type,
                    str(link.source_id),
                    link.requested_keyword,
                    query_keyword,
                    link.fetched_at,
                    source_url,
                    float(link.relevance_score),
                    int(bool(link.accepted)),
                    link.fetch_source,
                    link.rejection_reason,
                    _now_iso(),
                ),
            )
            row = connection.execute(
                """SELECT * FROM crawl_evidence_links
                   WHERE crawl_id = ? AND platform = ? AND content_type = ?
                     AND source_id = ? AND requested_keyword = ?""",
                (
                    link.crawl_id,
                    link.platform,
                    link.content_type,
                    str(link.source_id),
                    link.requested_keyword,
                ),
            ).fetchone()
            if row is None:
                raise RuntimeError("Evidence link could not be verified after insert")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        return self._combine(row, source)

    def query(
        self,
        *,
        crawl_id: str,
        platform: Optional[str] = None,
        accepted: Optional[bool] = None,
        content_type: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        crawl_id = str(crawl_id or "").strip()
        if not crawl_id:
            raise ValueError("crawl_id is required")
        clauses = ["crawl_id = ?"]
        values: List[Any] = [crawl_id]
        if platform is not None:
            clauses.append("platform = ?")
            values.append(platform)
        if accepted is not None:
            clauses.append("accepted = ?")
            values.append(int(bool(accepted)))
        if content_type is not None:
            clauses.append("content_type = ?")
            values.append(content_type)
        values.extend((min(500, max(1, int(limit))), max(0, int(offset))))
        connection = self._connection_factory()
        try:
            rows = connection.execute(
                f"""SELECT * FROM crawl_evidence_links
                    WHERE {' AND '.join(clauses)}
                    ORDER BY created_at, evidence_id LIMIT ? OFFSET ?""",
                values,
            ).fetchall()
            result = []
            for row in rows:
                spec = self._source_spec(row["platform"], row["content_type"])
                source = self._read_source(connection, spec, row["source_id"])
                if source is not None:
                    result.append(self._combine(row, source))
            return result
        finally:
            connection.close()

    @staticmethod
    def _source_spec(platform: str, content_type: str) -> _SourceSpec:
        try:
            return _CONTENT_SOURCES[(platform, content_type)]
        except KeyError as exc:
            raise ValueError(f"Unsupported evidence source: {platform}/{content_type}") from exc

    @staticmethod
    def _read_source(connection, spec: _SourceSpec, source_id: str):
        columns = {
            row[1]
            for row in connection.execute(
                f"PRAGMA table_info({spec.table})"
            ).fetchall()
        }
        fetched_column = spec.fetched_column if spec.fetched_column in columns else "add_ts"
        return connection.execute(
            f"""SELECT CAST({spec.id_column} AS TEXT) AS source_id,
                       {spec.title_expression} AS title,
                       {spec.content_expression} AS content,
                       {spec.url_expression} AS source_url,
                       {spec.keyword_column} AS source_keyword,
                       {fetched_column} AS source_add_ts
                FROM {spec.table} WHERE {spec.id_column} = ?""",
            (source_id,),
        ).fetchone()

    @staticmethod
    def _combine(link_row, source_row) -> Dict[str, Any]:
        item = dict(link_row)
        item["accepted"] = bool(item["accepted"])
        source_url = str(item.get("source_url") or "").strip()
        item.update(dict(source_row))
        item["source_url"] = source_url or str(item.get("source_url") or "")
        item["database_verified"] = True
        return item
