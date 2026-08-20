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


def test_create_tables_migrates_legacy_weibo_columns(monkeypatch):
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
                    CREATE TABLE weibo_note (
                        id INTEGER PRIMARY KEY,
                        user_id VARCHAR(64),
                        nickname VARCHAR(64),
                        avatar VARCHAR(255),
                        gender VARCHAR(12),
                        profile_url VARCHAR(255),
                        ip_location VARCHAR(32),
                        add_ts BIGINT NOT NULL,
                        last_modify_ts BIGINT NOT NULL,
                        note_id VARCHAR(64) NOT NULL,
                        content TEXT,
                        create_time BIGINT NOT NULL,
                        create_date_time VARCHAR(32) NOT NULL,
                        liked_count VARCHAR(16),
                        comments_count VARCHAR(16),
                        shared_count VARCHAR(16),
                        note_url VARCHAR(512)
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE weibo_note_comment (
                        id INTEGER PRIMARY KEY,
                        user_id VARCHAR(64),
                        nickname VARCHAR(64),
                        avatar VARCHAR(255),
                        gender VARCHAR(12),
                        profile_url VARCHAR(255),
                        ip_location VARCHAR(32),
                        add_ts BIGINT NOT NULL,
                        last_modify_ts BIGINT NOT NULL,
                        comment_id VARCHAR(64) NOT NULL,
                        note_id VARCHAR(64) NOT NULL,
                        content TEXT,
                        create_time BIGINT NOT NULL,
                        create_date_time VARCHAR(32) NOT NULL,
                        comment_like_count VARCHAR(16) NOT NULL,
                        sub_comment_count VARCHAR(16) NOT NULL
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
                    for column in inspect(sync_conn).get_columns("weibo_note")
                }
            )
            comment_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("weibo_note_comment")
                }
            )
        await engine.dispose()
        return note_columns, comment_columns

    note_columns, comment_columns = asyncio.run(_scenario())

    assert {"creator_hash", "source_keyword"} <= note_columns
    assert {"creator_hash", "parent_comment_id"} <= comment_columns


def test_tables_sql_includes_weibo_creator_hash_migration():
    schema_path = MEDIA_CRAWLER_ROOT / "schema" / "tables.sql"
    schema_sql = schema_path.read_text(encoding="utf-8", errors="ignore").lower()

    assert "alter table weibo_note add column `creator_hash`" in schema_sql
    assert "alter table weibo_note_comment add column `creator_hash`" in schema_sql
