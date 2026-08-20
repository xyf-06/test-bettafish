import sqlite3
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, inspect, text

from mcp_server.crawl_evidence import CrawlEvidenceRepository
from mcp_server.crawl_job_store import CrawlJobStore
import mcp_server.sqlalchemy_evidence as sqlalchemy_evidence
from mcp_server.sqlalchemy_evidence import (
    SqlAlchemyEvidenceRepository,
    _migration_statements,
)


def _create_legacy_job_store(path):
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE crawl_runs (
                crawl_id TEXT PRIMARY KEY,
                contract_id TEXT NOT NULL,
                contract_version INTEGER NOT NULL,
                contract_json TEXT NOT NULL,
                cancellation_requested INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE crawl_platform_runs (
                crawl_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                state TEXT NOT NULL,
                login_state TEXT NOT NULL DEFAULT 'unknown',
                matched_count INTEGER NOT NULL DEFAULT 0,
                fetched_count INTEGER NOT NULL DEFAULT 0,
                persisted_count INTEGER NOT NULL DEFAULT 0,
                linked_count INTEGER NOT NULL DEFAULT 0,
                accepted_count INTEGER NOT NULL DEFAULT 0,
                rejected_count INTEGER NOT NULL DEFAULT 0,
                duplicate_count INTEGER NOT NULL DEFAULT 0,
                error_code TEXT,
                error_message TEXT,
                heartbeat_at TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (crawl_id, platform)
            );
            """
        )


def _create_legacy_evidence_table(connection):
    statement = """CREATE TABLE crawl_evidence_links (
            evidence_id TEXT PRIMARY KEY,
            crawl_id TEXT NOT NULL,
            contract_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            content_type TEXT NOT NULL,
            source_id TEXT NOT NULL,
            requested_keyword TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            relevance_score REAL NOT NULL,
            accepted INTEGER NOT NULL,
            rejection_reason TEXT,
            created_at TEXT NOT NULL
        )"""
    if hasattr(connection, "exec_driver_sql"):
        connection.exec_driver_sql(statement)
    else:
        connection.execute(statement)


def test_legacy_platform_rows_gain_outcome_defaults(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    _create_legacy_job_store(path)

    CrawlJobStore(path)

    with sqlite3.connect(path) as connection:
        columns = {
            row[1]: row[4]
            for row in connection.execute("PRAGMA table_info(crawl_platform_runs)")
        }
    assert columns["fetch_state"] == "'queued'"
    assert columns["fetch_source"] == "'none'"
    assert columns["verification_required"] == "0"


def test_legacy_sqlite_evidence_links_gain_binding_defaults(tmp_path):
    path = tmp_path / "content.sqlite3"
    with sqlite3.connect(path) as connection:
        _create_legacy_evidence_table(connection)

    repository = CrawlEvidenceRepository.sqlite(path)
    repository.initialize_schema()

    with sqlite3.connect(path) as connection:
        columns = {
            row[1]: row[4]
            for row in connection.execute("PRAGMA table_info(crawl_evidence_links)")
        }
    assert columns["job_id"] == "''"
    assert columns["query_keyword"] == "''"
    assert columns["fetch_source"] == "'api'"
    assert columns["source_url"] == "''"


def test_legacy_sqlalchemy_evidence_links_gain_binding_defaults(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'content.sqlite3'}")
    with engine.begin() as connection:
        _create_legacy_evidence_table(connection)

    repository = SqlAlchemyEvidenceRepository(engine)
    repository.initialize_schema()

    columns = {column["name"] for column in inspect(engine).get_columns("crawl_evidence_links")}
    assert {"job_id", "query_keyword", "fetch_source", "source_url"} <= columns


def test_mysql_text_migration_avoids_unsupported_default_value():
    statements = _migration_statements(
        "mysql", "crawl_evidence_links", "source_url"
    )

    assert statements == (
        "ALTER TABLE crawl_evidence_links ADD COLUMN source_url TEXT NULL",
        "UPDATE crawl_evidence_links SET source_url = '' WHERE source_url IS NULL",
        "ALTER TABLE crawl_evidence_links MODIFY COLUMN source_url TEXT NOT NULL",
    )
    assert all("DEFAULT" not in statement for statement in statements)


class _MigrationConnection:
    def __init__(self, columns):
        self.columns = columns
        self.statements = []

    def exec_driver_sql(self, statement):
        self.statements.append(statement)
        if "ADD COLUMN source_url" in statement:
            self.columns["source_url"] = {
                "name": "source_url",
                "nullable": True,
            }
        elif "MODIFY COLUMN source_url" in statement:
            self.columns["source_url"]["nullable"] = False


class _MigrationEngine:
    def __init__(self, dialect_name, columns):
        self.dialect = SimpleNamespace(name=dialect_name)
        self.connection = _MigrationConnection(columns)

    def begin(self):
        connection = self.connection

        class _Context:
            def __enter__(self):
                return connection

            def __exit__(self, exc_type, exc_value, traceback):
                return False

        return _Context()


def _repository_for_migration(monkeypatch, dialect_name, columns):
    engine = _MigrationEngine(dialect_name, columns)
    repository = SqlAlchemyEvidenceRepository(engine)
    monkeypatch.setattr(repository.metadata, "create_all", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        sqlalchemy_evidence,
        "inspect",
        lambda inspected_engine: SimpleNamespace(
            get_columns=lambda table_name: list(columns.values())
        ),
    )
    return repository, engine.connection.statements


@pytest.mark.parametrize("dialect_name", ("mysql", "mariadb"))
def test_mysql_family_initialize_schema_migrates_missing_text_column_once(
    monkeypatch, dialect_name
):
    columns = {
        name: {"name": name, "nullable": False}
        for name in ("job_id", "query_keyword", "fetch_source")
    }
    repository, statements = _repository_for_migration(
        monkeypatch, dialect_name, columns
    )

    repository.initialize_schema()

    assert statements == list(
        _migration_statements(dialect_name, "crawl_evidence_links", "source_url")
    )
    assert columns["source_url"]["nullable"] is False

    statements.clear()
    repository.initialize_schema()
    assert statements == []


def test_mysql_initialize_schema_resumes_nullable_text_migration(monkeypatch):
    columns = {
        name: {"name": name, "nullable": False}
        for name in ("job_id", "query_keyword", "fetch_source")
    }
    columns["source_url"] = {"name": "source_url", "nullable": True}
    repository, statements = _repository_for_migration(monkeypatch, "mysql", columns)

    repository.initialize_schema()

    assert statements == list(
        _migration_statements("mysql", "crawl_evidence_links", "source_url")[1:]
    )
    assert columns["source_url"]["nullable"] is False

    statements.clear()
    repository.initialize_schema()
    assert statements == []


def test_sqlalchemy_uses_add_ts_when_legacy_source_has_no_last_modify_ts(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'content.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(
            text(
                """CREATE TABLE weibo_note (
                    note_id TEXT PRIMARY KEY,
                    content TEXT,
                    note_url TEXT,
                    source_keyword TEXT,
                    add_ts INTEGER
                )"""
            )
        )
        connection.execute(
            text(
                """INSERT INTO weibo_note
                   (note_id, content, note_url, source_keyword, add_ts)
                   VALUES ('wb-1', 'Acme feedback', 'https://wb/1', 'Acme', 2000)"""
            )
        )
    repository = SqlAlchemyEvidenceRepository(engine)

    rows = repository.find_sources(
        platform="wb",
        content_type="content",
        keywords=("Acme",),
        started_at="1970-01-01T00:00:01+00:00",
    )

    assert [row["source_id"] for row in rows] == ["wb-1"]
