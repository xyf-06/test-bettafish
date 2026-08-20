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


def test_create_tables_migrates_legacy_zhihu_columns(monkeypatch):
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
                    CREATE TABLE zhihu_content (
                        id INTEGER PRIMARY KEY,
                        content_id VARCHAR(64) NOT NULL,
                        content_type VARCHAR(16) NOT NULL,
                        content_text TEXT,
                        content_url VARCHAR(255) NOT NULL,
                        question_id VARCHAR(64),
                        title VARCHAR(255) NOT NULL,
                        desc TEXT,
                        created_time VARCHAR(32) NOT NULL,
                        updated_time VARCHAR(32) NOT NULL,
                        voteup_count INTEGER NOT NULL DEFAULT 0,
                        comment_count INTEGER NOT NULL DEFAULT 0,
                        user_id VARCHAR(64) NOT NULL,
                        user_link VARCHAR(255) NOT NULL,
                        user_nickname VARCHAR(64) NOT NULL,
                        user_avatar VARCHAR(255) NOT NULL,
                        user_url_token VARCHAR(255) NOT NULL,
                        add_ts BIGINT NOT NULL,
                        last_modify_ts BIGINT NOT NULL
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE zhihu_comment (
                        id INTEGER PRIMARY KEY,
                        comment_id VARCHAR(64) NOT NULL,
                        parent_comment_id VARCHAR(64),
                        content TEXT NOT NULL,
                        publish_time VARCHAR(32) NOT NULL,
                        ip_location VARCHAR(64),
                        sub_comment_count INTEGER NOT NULL DEFAULT 0,
                        like_count INTEGER NOT NULL DEFAULT 0,
                        dislike_count INTEGER NOT NULL DEFAULT 0,
                        content_id VARCHAR(64) NOT NULL,
                        content_type VARCHAR(16) NOT NULL,
                        user_id VARCHAR(64) NOT NULL,
                        user_link VARCHAR(255) NOT NULL,
                        user_nickname VARCHAR(64) NOT NULL,
                        user_avatar VARCHAR(255) NOT NULL,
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
            content_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("zhihu_content")
                }
            )
            comment_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("zhihu_comment")
                }
            )
        await engine.dispose()
        return content_columns, comment_columns

    content_columns, comment_columns = asyncio.run(_scenario())

    assert {"creator_hash", "source_keyword"} <= content_columns
    assert {"creator_hash"} <= comment_columns


def test_tables_sql_includes_zhihu_creator_hash_migration():
    schema_path = MEDIA_CRAWLER_ROOT / "schema" / "tables.sql"
    schema_sql = schema_path.read_text(encoding="utf-8", errors="ignore").lower()

    assert "alter table zhihu_content add column `creator_hash`" in schema_sql
    assert "alter table zhihu_comment add column `creator_hash`" in schema_sql
