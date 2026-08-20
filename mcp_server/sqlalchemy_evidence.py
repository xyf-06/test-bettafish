"""SQLAlchemy evidence backend for MindSpider content databases."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Index,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    and_,
    select,
    inspect,
)
from sqlalchemy.exc import IntegrityError

from .crawl_evidence import EvidenceLink, EvidenceOwnershipError, _CONTENT_SOURCES
from .crawl_job_store import CrawlJobStore
from .mindspider_executor import derive_search_keywords


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _timestamp_milliseconds(value: Any) -> int:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


_MIGRATION_DEFINITIONS = {
    "job_id": "VARCHAR(80) NOT NULL DEFAULT ''",
    "query_keyword": "VARCHAR(255) NOT NULL DEFAULT ''",
    "fetch_source": "VARCHAR(20) NOT NULL DEFAULT 'api'",
    "source_url": "TEXT NOT NULL DEFAULT ''",
}


def _migration_statements(
    dialect_name: str, table_name: str, column_name: str
) -> tuple[str, ...]:
    if column_name == "source_url" and dialect_name in {"mysql", "mariadb"}:
        return (
            f"ALTER TABLE {table_name} ADD COLUMN source_url TEXT NULL",
            f"UPDATE {table_name} SET source_url = '' WHERE source_url IS NULL",
            f"ALTER TABLE {table_name} MODIFY COLUMN source_url TEXT NOT NULL",
        )
    return (
        f"ALTER TABLE {table_name} ADD COLUMN {column_name} "
        f"{_MIGRATION_DEFINITIONS[column_name]}",
    )


class SqlAlchemyEvidenceRepository:
    def __init__(self, engine):
        self.engine = engine
        self.metadata = MetaData()
        self.links = Table(
            "crawl_evidence_links",
            self.metadata,
            Column("evidence_id", String(80), primary_key=True),
            Column("job_id", String(80), nullable=False),
            Column("crawl_id", String(80), nullable=False),
            Column("contract_id", String(64), nullable=False),
            Column("platform", String(20), nullable=False),
            Column("content_type", String(30), nullable=False),
            Column("source_id", String(255), nullable=False),
            Column("requested_keyword", String(255), nullable=False),
            Column("query_keyword", String(255), nullable=False),
            Column("fetched_at", String(40), nullable=False),
            Column("source_url", Text, nullable=False),
            Column("relevance_score", Float, nullable=False),
            Column("accepted", Boolean, nullable=False),
            Column("fetch_source", String(20), nullable=False, server_default="api"),
            Column("rejection_reason", String(100)),
            Column("created_at", String(40), nullable=False),
            UniqueConstraint(
                "crawl_id",
                "platform",
                "content_type",
                "source_id",
                "requested_keyword",
                name="uq_crawl_evidence_source_keyword",
            ),
        )
        Index("idx_crawl_evidence_accepted", self.links.c.crawl_id, self.links.c.accepted)
        Index(
            "idx_crawl_evidence_source",
            self.links.c.platform,
            self.links.c.content_type,
            self.links.c.source_id,
        )
        Index("idx_crawl_evidence_contract", self.links.c.contract_id, self.links.c.crawl_id)

    def initialize_schema(self) -> None:
        self.metadata.create_all(self.engine, tables=[self.links])
        columns = {
            column["name"]: column
            for column in inspect(self.engine).get_columns(self.links.name)
        }
        dialect_name = self.engine.dialect.name
        with self.engine.begin() as connection:
            for column in _MIGRATION_DEFINITIONS:
                statements = ()
                if column not in columns:
                    statements = _migration_statements(
                        dialect_name, self.links.name, column
                    )
                elif (
                    column == "source_url"
                    and dialect_name in {"mysql", "mariadb"}
                    and columns[column].get("nullable", True)
                ):
                    statements = _migration_statements(
                        dialect_name, self.links.name, column
                    )[1:]
                for statement in statements:
                    connection.exec_driver_sql(statement)

    def find_sources(
        self,
        *,
        platform: str,
        content_type: str,
        keywords: Sequence[str],
        started_at: Any,
    ) -> List[Dict[str, Any]]:
        if not keywords:
            return []
        table, spec = self._source_table(platform, content_type)
        fetched_column = self._fetched_column(table, spec)
        statement = (
            select(
                table.c[spec.id_column].cast(String).label("source_id"),
                self._column_or_literal(table, spec.title_expression, "title"),
                self._column_or_literal(table, spec.content_expression, "content"),
                table.c[self._plain_column(spec.url_expression)].label("source_url"),
                table.c[spec.keyword_column].label("source_keyword"),
                fetched_column.label("source_add_ts"),
            )
            .where(table.c[spec.keyword_column].in_(list(keywords)))
            .where(fetched_column >= _timestamp_milliseconds(started_at))
            .order_by(fetched_column, table.c[spec.id_column])
        )
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(statement).mappings().all()]

    def link_for_job(self, store: CrawlJobStore, link: EvidenceLink) -> Dict[str, Any]:
        snapshot = store.get_crawl(link.crawl_id)
        platforms = {row["platform"] for row in snapshot["platforms"]}
        if snapshot["contract_id"] != link.contract_id or link.platform not in platforms:
            raise EvidenceOwnershipError(
                f"Evidence does not belong to {link.crawl_id}/{link.contract_id}/{link.platform}"
            )
        source = self._read_source(link.platform, link.content_type, str(link.source_id))
        if source is None:
            raise RuntimeError("Evidence source disappeared during verification")
        source_url = str(link.source_url or source.get("source_url") or "").strip()
        if link.accepted and not source_url:
            raise EvidenceOwnershipError("Accepted evidence requires a source URL")
        query_keyword = str(link.query_keyword or link.requested_keyword or "").strip()
        if not query_keyword:
            raise EvidenceOwnershipError("Evidence query_keyword is required")
        values = {
            "evidence_id": f"evidence_{uuid.uuid4().hex}",
            "job_id": snapshot["job_id"],
            "crawl_id": link.crawl_id,
            "contract_id": link.contract_id,
            "platform": link.platform,
            "content_type": link.content_type,
            "source_id": str(link.source_id),
            "requested_keyword": link.requested_keyword,
            "query_keyword": query_keyword,
            "fetched_at": link.fetched_at,
            "source_url": source_url,
            "relevance_score": float(link.relevance_score),
            "accepted": bool(link.accepted),
            "fetch_source": link.fetch_source,
            "rejection_reason": link.rejection_reason,
            "created_at": _now_iso(),
        }
        inserted = True
        try:
            with self.engine.begin() as connection:
                connection.execute(self.links.insert().values(**values))
        except IntegrityError:
            inserted = False
        item = self._get_link(
            link.crawl_id,
            link.platform,
            link.content_type,
            str(link.source_id),
            link.requested_keyword,
        )
        if item is None:
            raise RuntimeError("Evidence link could not be verified after insert")
        source_url = str(item.get("source_url") or "").strip()
        item.update(source)
        item["source_url"] = source_url or str(item.get("source_url") or "")
        item["database_verified"] = True
        item["inserted"] = inserted
        return item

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
        clauses = [self.links.c.crawl_id == str(crawl_id)]
        if platform is not None:
            clauses.append(self.links.c.platform == platform)
        if accepted is not None:
            clauses.append(self.links.c.accepted == bool(accepted))
        if content_type is not None:
            clauses.append(self.links.c.content_type == content_type)
        statement = (
            select(self.links)
            .where(and_(*clauses))
            .order_by(self.links.c.created_at, self.links.c.evidence_id)
            .limit(min(500, max(1, int(limit))))
            .offset(max(0, int(offset)))
        )
        with self.engine.connect() as connection:
            links = [dict(row) for row in connection.execute(statement).mappings().all()]
        result = []
        for item in links:
            source = self._read_source(item["platform"], item["content_type"], item["source_id"])
            if source is not None:
                source_url = str(item.get("source_url") or "").strip()
                item.update(source)
                item["source_url"] = source_url or str(item.get("source_url") or "")
                item["accepted"] = bool(item["accepted"])
                item["database_verified"] = True
                result.append(item)
        return result

    def _get_link(self, crawl_id, platform, content_type, source_id, keyword):
        statement = select(self.links).where(
            and_(
                self.links.c.crawl_id == crawl_id,
                self.links.c.platform == platform,
                self.links.c.content_type == content_type,
                self.links.c.source_id == source_id,
                self.links.c.requested_keyword == keyword,
            )
        )
        with self.engine.connect() as connection:
            row = connection.execute(statement).mappings().first()
        return dict(row) if row else None

    def _read_source(self, platform, content_type, source_id):
        table, spec = self._source_table(platform, content_type)
        fetched_column = self._fetched_column(table, spec)
        statement = select(
            table.c[spec.id_column].cast(String).label("source_id"),
            self._column_or_literal(table, spec.title_expression, "title"),
            self._column_or_literal(table, spec.content_expression, "content"),
            table.c[self._plain_column(spec.url_expression)].label("source_url"),
            table.c[spec.keyword_column].label("source_keyword"),
            fetched_column.label("source_add_ts"),
        ).where(table.c[spec.id_column].cast(String) == str(source_id))
        with self.engine.connect() as connection:
            row = connection.execute(statement).mappings().first()
        return dict(row) if row else None

    def _source_table(self, platform, content_type):
        try:
            spec = _CONTENT_SOURCES[(platform, content_type)]
        except KeyError as exc:
            raise ValueError(f"Unsupported evidence source: {platform}/{content_type}") from exc
        return Table(spec.table, MetaData(), autoload_with=self.engine), spec

    @staticmethod
    def _fetched_column(table, spec):
        if spec.fetched_column in table.c:
            return table.c[spec.fetched_column]
        if "add_ts" in table.c:
            return table.c.add_ts
        raise ValueError(f"Source table {spec.table} has no supported fetch timestamp column")

    @staticmethod
    def _plain_column(expression: str) -> str:
        return expression.strip()

    @staticmethod
    def _column_or_literal(table, expression: str, label: str):
        expression = expression.strip()
        if expression == "''":
            from sqlalchemy import literal

            return literal("").label(label)
        if expression.startswith("COALESCE("):
            column_name = expression[len("COALESCE(") :].split(",", 1)[0].strip()
            from sqlalchemy import func

            return func.coalesce(table.c[column_name], "").label(label)
        return table.c[expression].label(label)


class SqlAlchemyEvidenceVerifier:
    def __init__(self, store: CrawlJobStore, repository: SqlAlchemyEvidenceRepository):
        self.store = store
        self.repository = repository

    def verify(self, *, crawl_id, contract, platform, keywords, started_at):
        anchored_keywords = derive_search_keywords(contract, keywords)
        sources = self.repository.find_sources(
            platform=platform,
            content_type="content",
            keywords=anchored_keywords,
            started_at=started_at,
        )
        anchors = tuple(
            value.casefold()
            for value in (contract.topic, *contract.topic_aliases)
            if str(value).strip()
        )
        facets = tuple(
            str(value).casefold()
            for value in contract.facets
            if str(value).strip()
        )
        linked = 0
        duplicates = 0
        accepted = 0
        rejected = 0
        for source in sources:
            haystack = " ".join(
                str(source.get(field) or "")
                for field in ("title", "content")
            ).casefold()
            is_relevant = any(anchor in haystack for anchor in anchors)
            facet_matched = any(facet in haystack for facet in facets)
            source_url = str(source.get("source_url") or "").strip()
            rejection_reason = None
            if not source_url:
                rejection_reason = "missing_source_url"
            elif not is_relevant:
                rejection_reason = "topic_or_alias_not_found"
            is_accepted = rejection_reason is None
            evidence = self.repository.link_for_job(
                self.store,
                EvidenceLink(
                    crawl_id=crawl_id,
                    contract_id=contract.contract_id,
                    platform=platform,
                    content_type="content",
                    source_id=source["source_id"],
                    requested_keyword=source["source_keyword"],
                    fetched_at=_now_iso(),
                    relevance_score=(
                        1.0 if is_accepted and facet_matched else 0.75 if is_accepted else 0.0
                    ),
                    accepted=is_accepted,
                    rejection_reason=rejection_reason,
                ),
            )
            if evidence["inserted"]:
                linked += 1
            else:
                duplicates += 1
            if is_accepted:
                accepted += 1
            else:
                rejected += 1
        return {
            "matched_count": len(sources),
            "fetched_count": len(sources),
            "persisted_count": len(sources),
            "linked_count": linked,
            "accepted_count": accepted,
            "rejected_count": rejected,
            "duplicate_count": duplicates,
        }
