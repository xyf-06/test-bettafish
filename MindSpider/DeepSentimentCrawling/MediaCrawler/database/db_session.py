# -*- coding: utf-8 -*-
# Copyright (c) 2025 relakkes@gmail.com
#
# This file is part of MediaCrawler project.
# Repository: https://github.com/NanmiCoder/MediaCrawler/blob/main/database/db_session.py
# GitHub: https://github.com/NanmiCoder
# Licensed under NON-COMMERCIAL LEARNING LICENSE 1.1
#
# 声明：本代码仅供学习和研究目的使用。使用者应遵守以下原则：
# 1. 不得用于任何商业用途。
# 2. 使用时应遵守目标平台的使用条款和robots.txt规则。
# 3. 不得进行大规模爬取或对平台造成运营干扰。
# 4. 应合理控制请求频率，避免给目标平台带来不必要的负担。
# 5. 不得用于任何非法或不当的用途。
#
# 详细许可条款请参阅项目根目录下的LICENSE文件。
# 使用本代码即表示您同意遵守上述原则和LICENSE中的所有条款。

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from contextlib import asynccontextmanager
from .models import Base
import config
# database/db_session.py 第25行附近
try:
    from config.db_config import mysql_db_config, sqlite_db_config, postgres_db_config
except ImportError:
    from config.db_config import mysql_db_config, sqlite_db_config
    postgres_db_config = None
# Keep a cache of engines
_engines = {}


_LEGACY_DOUYIN_COLUMN_DEFINITIONS = {
    "douyin_aweme": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "source_keyword": {
            "mysql": "`source_keyword` varchar(255) DEFAULT '' COMMENT 'source keyword'",
            "sqlite": "source_keyword VARCHAR(255) DEFAULT ''",
            "postgres": "source_keyword VARCHAR(255) DEFAULT ''",
        },
    },
    "douyin_aweme_comment": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "parent_comment_id": {
            "mysql": "`parent_comment_id` varchar(255) DEFAULT '' COMMENT 'parent comment id'",
            "sqlite": "parent_comment_id VARCHAR(255) DEFAULT ''",
            "postgres": "parent_comment_id VARCHAR(255) DEFAULT ''",
        },
        "like_count": {
            "mysql": "`like_count` varchar(255) NOT NULL DEFAULT '0' COMMENT 'like count'",
            "sqlite": "like_count VARCHAR(255) NOT NULL DEFAULT '0'",
            "postgres": "like_count VARCHAR(255) NOT NULL DEFAULT '0'",
        },
        "pictures": {
            "mysql": "`pictures` varchar(500) NOT NULL DEFAULT '' COMMENT 'comment image list'",
            "sqlite": "pictures VARCHAR(500) NOT NULL DEFAULT ''",
            "postgres": "pictures VARCHAR(500) NOT NULL DEFAULT ''",
        },
    },
}


_LEGACY_BILIBILI_COLUMN_DEFINITIONS = {
    "bilibili_video": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "source_keyword": {
            "mysql": "`source_keyword` varchar(255) DEFAULT '' COMMENT 'source keyword'",
            "sqlite": "source_keyword VARCHAR(255) DEFAULT ''",
            "postgres": "source_keyword VARCHAR(255) DEFAULT ''",
        },
    },
    "bilibili_video_comment": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "parent_comment_id": {
            "mysql": "`parent_comment_id` varchar(255) DEFAULT NULL COMMENT 'parent comment id'",
            "sqlite": "parent_comment_id VARCHAR(255) DEFAULT NULL",
            "postgres": "parent_comment_id VARCHAR(255) DEFAULT NULL",
        },
        "like_count": {
            "mysql": "`like_count` varchar(255) NOT NULL DEFAULT '0' COMMENT 'like count'",
            "sqlite": "like_count VARCHAR(255) NOT NULL DEFAULT '0'",
            "postgres": "like_count VARCHAR(255) NOT NULL DEFAULT '0'",
        },
    },
}


_LEGACY_WEIBO_COLUMN_DEFINITIONS = {
    "weibo_note": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "source_keyword": {
            "mysql": "`source_keyword` varchar(255) DEFAULT '' COMMENT 'source keyword'",
            "sqlite": "source_keyword VARCHAR(255) DEFAULT ''",
            "postgres": "source_keyword VARCHAR(255) DEFAULT ''",
        },
    },
    "weibo_note_comment": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "parent_comment_id": {
            "mysql": "`parent_comment_id` varchar(255) DEFAULT NULL COMMENT 'parent comment id'",
            "sqlite": "parent_comment_id VARCHAR(255) DEFAULT NULL",
            "postgres": "parent_comment_id VARCHAR(255) DEFAULT NULL",
        },
    },
}


_LEGACY_ZHIHU_COLUMN_DEFINITIONS = {
    "zhihu_content": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "source_keyword": {
            "mysql": "`source_keyword` varchar(255) DEFAULT '' COMMENT 'source keyword'",
            "sqlite": "source_keyword VARCHAR(255) DEFAULT ''",
            "postgres": "source_keyword VARCHAR(255) DEFAULT ''",
        },
    },
    "zhihu_comment": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
    },
}


_LEGACY_TIEBA_COLUMN_DEFINITIONS = {
    "tieba_note": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "source_keyword": {
            "mysql": "`source_keyword` varchar(255) DEFAULT '' COMMENT 'source keyword'",
            "sqlite": "source_keyword VARCHAR(255) DEFAULT ''",
            "postgres": "source_keyword VARCHAR(255) DEFAULT ''",
        },
    },
    "tieba_comment": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
    },
}


_LEGACY_KUAISHOU_COLUMN_DEFINITIONS = {
    "kuaishou_video": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
        "source_keyword": {
            "mysql": "`source_keyword` varchar(255) DEFAULT '' COMMENT 'source keyword'",
            "sqlite": "source_keyword VARCHAR(255) DEFAULT ''",
            "postgres": "source_keyword VARCHAR(255) DEFAULT ''",
        },
    },
    "kuaishou_video_comment": {
        "creator_hash": {
            "mysql": "`creator_hash` varchar(64) DEFAULT NULL COMMENT 'creator anonymized hash'",
            "sqlite": "creator_hash VARCHAR(64) DEFAULT NULL",
            "postgres": "creator_hash VARCHAR(64) DEFAULT NULL",
        },
    },
}


def _schema_dialect(db_type: str):
    if db_type in ("db", "mysql"):
        return "mysql"
    if db_type == "sqlite":
        return "sqlite"
    if db_type in ("postgres", "postgresql"):
        return "postgres"
    return None


def _quote_table(table_name: str, dialect: str) -> str:
    if dialect == "mysql":
        return f"`{table_name}`"
    return table_name


async def migrate_legacy_douyin_columns(conn, db_type: str):
    """Add columns required by the current Douyin ORM to pre-existing old tables.

    SQLAlchemy create_all() intentionally does not alter an existing table. This
    keeps legacy MediaCrawler databases usable after the storage model switched
    from raw user identifiers to creator_hash.
    """

    await _migrate_legacy_columns(conn, db_type, _LEGACY_DOUYIN_COLUMN_DEFINITIONS)


async def migrate_legacy_bilibili_columns(conn, db_type: str):
    """Add columns required by the current Bilibili ORM to pre-existing old tables."""

    await _migrate_legacy_columns(conn, db_type, _LEGACY_BILIBILI_COLUMN_DEFINITIONS)


async def migrate_legacy_weibo_columns(conn, db_type: str):
    """Add columns required by the current Weibo ORM to pre-existing old tables."""

    await _migrate_legacy_columns(conn, db_type, _LEGACY_WEIBO_COLUMN_DEFINITIONS)


async def migrate_legacy_zhihu_columns(conn, db_type: str):
    """Add columns required by the current Zhihu ORM to pre-existing old tables."""

    await _migrate_legacy_columns(conn, db_type, _LEGACY_ZHIHU_COLUMN_DEFINITIONS)


async def migrate_legacy_tieba_columns(conn, db_type: str):
    """Add columns required by the current Tieba ORM to pre-existing old tables."""

    await _migrate_legacy_columns(conn, db_type, _LEGACY_TIEBA_COLUMN_DEFINITIONS)


async def migrate_legacy_kuaishou_columns(conn, db_type: str):
    """Add columns required by the current Kuaishou ORM to pre-existing old tables."""

    await _migrate_legacy_columns(conn, db_type, _LEGACY_KUAISHOU_COLUMN_DEFINITIONS)


async def _migrate_legacy_columns(conn, db_type: str, legacy_column_definitions: dict):
    """Add missing columns needed by current ORM models to legacy tables."""

    dialect = _schema_dialect(db_type)
    if not dialect:
        return

    table_names = await conn.run_sync(
        lambda sync_conn: set(inspect(sync_conn).get_table_names())
    )

    for table_name, required_columns in legacy_column_definitions.items():
        if table_name not in table_names:
            continue

        existing_columns = await conn.run_sync(
            lambda sync_conn, current_table=table_name: {
                column["name"]
                for column in inspect(sync_conn).get_columns(current_table)
            }
        )

        for column_name, definitions in required_columns.items():
            if column_name in existing_columns:
                continue

            await conn.execute(
                text(
                    f"ALTER TABLE {_quote_table(table_name, dialect)} "
                    f"ADD COLUMN {definitions[dialect]}"
                )
            )
            existing_columns.add(column_name)


async def create_database_if_not_exists(db_type: str):
    if db_type == "mysql" or db_type == "db":
        # Connect to the server without a database
        server_url = f"mysql+asyncmy://{mysql_db_config['user']}:{mysql_db_config['password']}@{mysql_db_config['host']}:{mysql_db_config['port']}"
        engine = create_async_engine(server_url, echo=False)
        async with engine.connect() as conn:
            await conn.execute(text(f"CREATE DATABASE IF NOT EXISTS {mysql_db_config['db_name']}"))
        await engine.dispose()
    elif db_type == "postgres":
        # Connect to the default 'postgres' database
        server_url = f"postgresql+asyncpg://{postgres_db_config['user']}:{postgres_db_config['password']}@{postgres_db_config['host']}:{postgres_db_config['port']}/postgres"
        print(f"[init_db] Connecting to Postgres: host={postgres_db_config['host']}, port={postgres_db_config['port']}, user={postgres_db_config['user']}, dbname=postgres")
        # Isolation level AUTOCOMMIT is required for CREATE DATABASE
        engine = create_async_engine(server_url, echo=False, isolation_level="AUTOCOMMIT")
        async with engine.connect() as conn:
            # Check if database exists
            result = await conn.execute(text(f"SELECT 1 FROM pg_database WHERE datname = '{postgres_db_config['db_name']}'"))
            if not result.scalar():
                await conn.execute(text(f"CREATE DATABASE {postgres_db_config['db_name']}"))
        await engine.dispose()


def get_async_engine(db_type: str = None):
    if db_type is None:
        db_type = config.SAVE_DATA_OPTION

    if db_type in _engines:
        return _engines[db_type]

    if db_type in ["json", "jsonl", "csv"]:
        return None

    if db_type == "sqlite":
        db_url = f"sqlite+aiosqlite:///{sqlite_db_config['db_path']}"
    elif db_type == "mysql" or db_type == "db":
        db_url = f"mysql+asyncmy://{mysql_db_config['user']}:{mysql_db_config['password']}@{mysql_db_config['host']}:{mysql_db_config['port']}/{mysql_db_config['db_name']}"
    elif db_type == "postgres":
        db_url = f"postgresql+asyncpg://{postgres_db_config['user']}:{postgres_db_config['password']}@{postgres_db_config['host']}:{postgres_db_config['port']}/{postgres_db_config['db_name']}"
    else:
        raise ValueError(f"Unsupported database type: {db_type}")

    engine = create_async_engine(db_url, echo=False)
    _engines[db_type] = engine
    return engine


async def create_tables(db_type: str = None):
    if db_type is None:
        db_type = config.SAVE_DATA_OPTION
    await create_database_if_not_exists(db_type)
    engine = get_async_engine(db_type)
    if engine:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await migrate_legacy_douyin_columns(conn, db_type)
            await migrate_legacy_bilibili_columns(conn, db_type)
            await migrate_legacy_weibo_columns(conn, db_type)
            await migrate_legacy_zhihu_columns(conn, db_type)
            await migrate_legacy_tieba_columns(conn, db_type)
            await migrate_legacy_kuaishou_columns(conn, db_type)


@asynccontextmanager
async def get_session() -> AsyncSession:
    engine = get_async_engine(config.SAVE_DATA_OPTION)
    if not engine:
        yield None
        return
    AsyncSessionFactory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    session = AsyncSessionFactory()
    try:
        yield session
        await session.commit()
    except Exception as e:
        await session.rollback()
        raise e
    finally:
        await session.close()
