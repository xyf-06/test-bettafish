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


def test_create_tables_migrates_legacy_bilibili_columns(monkeypatch):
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
                    CREATE TABLE bilibili_video (
                        id INTEGER PRIMARY KEY,
                        user_id VARCHAR(64),
                        nickname VARCHAR(64),
                        avatar VARCHAR(255),
                        add_ts BIGINT NOT NULL,
                        last_modify_ts BIGINT NOT NULL,
                        video_id VARCHAR(64) NOT NULL,
                        video_type VARCHAR(16) NOT NULL,
                        title VARCHAR(500),
                        desc TEXT,
                        create_time BIGINT NOT NULL,
                        liked_count VARCHAR(16),
                        disliked_count VARCHAR(16),
                        video_play_count VARCHAR(16),
                        video_favorite_count VARCHAR(16),
                        video_share_count VARCHAR(16),
                        video_coin_count VARCHAR(16),
                        video_danmaku VARCHAR(16),
                        video_comment VARCHAR(16),
                        video_url VARCHAR(512),
                        video_cover_url VARCHAR(512)
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE bilibili_video_comment (
                        id INTEGER PRIMARY KEY,
                        user_id VARCHAR(64),
                        nickname VARCHAR(64),
                        sex VARCHAR(64),
                        sign TEXT,
                        avatar VARCHAR(255),
                        add_ts BIGINT NOT NULL,
                        last_modify_ts BIGINT NOT NULL,
                        comment_id VARCHAR(64) NOT NULL,
                        video_id VARCHAR(64) NOT NULL,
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
            video_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("bilibili_video")
                }
            )
            comment_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in inspect(sync_conn).get_columns("bilibili_video_comment")
                }
            )
        await engine.dispose()
        return video_columns, comment_columns

    video_columns, comment_columns = asyncio.run(_scenario())

    assert {"creator_hash", "source_keyword"} <= video_columns
    assert {"creator_hash", "parent_comment_id", "like_count"} <= comment_columns


def test_tables_sql_includes_bilibili_creator_hash_migration():
    schema_path = MEDIA_CRAWLER_ROOT / "schema" / "tables.sql"
    schema_sql = schema_path.read_text(encoding="utf-8", errors="ignore").lower()

    assert "alter table bilibili_video add column `creator_hash`" in schema_sql
    assert "alter table bilibili_video_comment add column `creator_hash`" in schema_sql
