import asyncio
import sys
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool


MEDIA_CRAWLER_ROOT = (
    Path(__file__).parents[1]
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
)
if str(MEDIA_CRAWLER_ROOT) not in sys.path:
    sys.path.insert(0, str(MEDIA_CRAWLER_ROOT))


def test_create_tables_migrates_legacy_tieba_columns(monkeypatch):
    from database import db_session

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
    )

    async def _scenario():
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    CREATE TABLE tieba_note (
                        id INTEGER PRIMARY KEY,
                        note_id VARCHAR(644) NOT NULL,
                        title VARCHAR(255) NOT NULL,
                        desc TEXT,
                        note_url VARCHAR(255) NOT NULL,
                        publish_time VARCHAR(255) NOT NULL,
                        user_link VARCHAR(255),
                        user_nickname VARCHAR(255),
                        user_avatar VARCHAR(255),
                        tieba_id VARCHAR(255),
                        tieba_name VARCHAR(255) NOT NULL,
                        tieba_link VARCHAR(255) NOT NULL,
                        total_replay_num INTEGER DEFAULT 0,
                        total_replay_page INTEGER DEFAULT 0,
                        ip_location VARCHAR(255),
                        add_ts BIGINT NOT NULL,
                        last_modify_ts BIGINT NOT NULL
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE tieba_comment (
                        id INTEGER PRIMARY KEY,
                        comment_id VARCHAR(255) NOT NULL,
                        parent_comment_id VARCHAR(255),
                        content TEXT NOT NULL,
                        user_link VARCHAR(255),
                        user_nickname VARCHAR(255),
                        user_avatar VARCHAR(255),
                        tieba_id VARCHAR(255),
                        tieba_name VARCHAR(255) NOT NULL,
                        tieba_link VARCHAR(255) NOT NULL,
                        publish_time VARCHAR(255),
                        ip_location VARCHAR(255),
                        sub_comment_count INTEGER DEFAULT 0,
                        note_id VARCHAR(255) NOT NULL,
                        note_url VARCHAR(255) NOT NULL,
                        add_ts BIGINT NOT NULL,
                        last_modify_ts BIGINT NOT NULL
                    )
                    """
                )
            )

        async def _skip_database_creation(db_type):
            return None

        monkeypatch.setattr(
            db_session,
            "create_database_if_not_exists",
            _skip_database_creation,
        )
        monkeypatch.setattr(db_session, "get_async_engine", lambda db_type=None: engine)

        await db_session.create_tables("sqlite")
        await db_session.create_tables("sqlite")

        async with engine.connect() as conn:
            note_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("tieba_note")
                }
            )
            comment_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("tieba_comment")
                }
            )
        await engine.dispose()
        return note_columns, comment_columns

    note_columns, comment_columns = asyncio.run(_scenario())

    assert {"creator_hash", "source_keyword"} <= note_columns
    assert {"creator_hash"} <= comment_columns


def test_tables_sql_includes_tieba_creator_hash_migration():
    schema_path = MEDIA_CRAWLER_ROOT / "schema" / "tables.sql"
    schema_sql = schema_path.read_text(encoding="utf-8", errors="ignore").lower()

    assert "alter table tieba_note add column `creator_hash`" in schema_sql
    assert "alter table tieba_comment add column `creator_hash`" in schema_sql
