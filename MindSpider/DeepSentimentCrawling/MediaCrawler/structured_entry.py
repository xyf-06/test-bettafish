"""MediaCrawler entrypoint with database settings supplied through the process environment."""

from __future__ import annotations

import asyncio
import os
from typing import Mapping


_ENVIRONMENT_FIELDS = {
    "MINDSPIDER_DB_HOST": "host",
    "MINDSPIDER_DB_USER": "user",
    "MINDSPIDER_DB_PASSWORD": "password",
    "MINDSPIDER_DB_NAME": "db_name",
    "MINDSPIDER_DB_PORT": "port",
}


def read_database_environment(environment: Mapping[str, str]) -> dict:
    result = {}
    for environment_name, field in _ENVIRONMENT_FIELDS.items():
        value = environment.get(environment_name)
        if value is None or str(value) == "":
            continue
        if field == "port":
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{environment_name} must be an integer") from exc
            if not 1 <= value <= 65535:
                raise ValueError(f"{environment_name} must be between 1 and 65535")
        result[field] = value
    return result


def apply_database_environment(overrides: dict) -> None:
    if not overrides:
        return
    from config import db_config

    db_config.mysql_db_config.update(overrides)
    db_config.postgresql_db_config.update(overrides)


def run() -> None:
    overrides = read_database_environment(os.environ)
    apply_database_environment(overrides)
    from main import cleanup, main

    try:
        asyncio.get_event_loop().run_until_complete(main())
    finally:
        cleanup()


if __name__ == "__main__":
    run()
