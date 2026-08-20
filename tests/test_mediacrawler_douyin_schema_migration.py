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


def test_create_tables_migrates_legacy_douyin_columns(monkeypatch):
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
                    CREATE TABLE douyin_aweme (
                        id INTEGER PRIMARY KEY,
                        nickname VARCHAR(64),
                        add_ts BIGINT,
                        last_modify_ts BIGINT,
                        aweme_id VARCHAR(64) NOT NULL,
                        aweme_type VARCHAR(16) NOT NULL,
                        title VARCHAR(1024),
                        desc TEXT,
                        create_time BIGINT NOT NULL,
                        liked_count VARCHAR(16),
                        comment_count VARCHAR(16),
                        share_count VARCHAR(16),
                        collected_count VARCHAR(16),
                        aweme_url VARCHAR(255),
                        cover_url VARCHAR(500),
                        video_download_url TEXT,
                        music_download_url TEXT,
                        note_download_url TEXT
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE douyin_aweme_comment (
                        id INTEGER PRIMARY KEY,
                        nickname VARCHAR(64),
                        add_ts BIGINT,
                        last_modify_ts BIGINT,
                        comment_id VARCHAR(64) NOT NULL,
                        aweme_id VARCHAR(64) NOT NULL,
                        content TEXT,
                        create_time BIGINT NOT NULL,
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
            aweme_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("douyin_aweme")
                }
            )
            comment_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("douyin_aweme_comment")
                }
            )
        await engine.dispose()
        return aweme_columns, comment_columns

    aweme_columns, comment_columns = asyncio.run(_scenario())

    assert {"creator_hash", "source_keyword"} <= aweme_columns
    assert {
        "creator_hash",
        "parent_comment_id",
        "like_count",
        "pictures",
    } <= comment_columns


def test_tables_sql_includes_douyin_creator_hash_migration():
    schema_path = (
        MEDIA_CRAWLER_ROOT
        / "schema"
        / "tables.sql"
    )
    schema_sql = schema_path.read_text(encoding="utf-8", errors="ignore").lower()

    assert "alter table douyin_aweme add column `creator_hash`" in schema_sql
    assert "alter table douyin_aweme_comment add column `creator_hash`" in schema_sql
