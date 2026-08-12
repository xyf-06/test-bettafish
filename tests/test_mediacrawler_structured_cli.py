import asyncio
import importlib
import sys
from pathlib import Path

import pytest

from mcp_server.error_codes import InvalidCrawlRequest
from mcp_server.mindspider_executor import MindSpiderCommand, redact_command


MEDIA_CRAWLER_ROOT = (
    Path(__file__).parent.parent
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
)


def _load_media_crawler_cli():
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    config = importlib.import_module("config")
    module = importlib.import_module("cmd_arg.arg")
    return config, module


def test_media_crawler_cli_overrides_limits_and_headless_without_editing_config_files():
    config, command_line = _load_media_crawler_cli()

    parsed = asyncio.run(
        command_line.parse_cmd(
            [
                "--platform",
                "wb",
                "--keywords",
                "Acme new product,Acme feedback",
                "--max_notes",
                "37",
                "--headless",
                "true",
                "--save_data_option",
                "sqlite",
            ]
        )
    )

    assert parsed.max_notes == 37
    assert parsed.headless is True
    assert config.CRAWLER_MAX_NOTES_COUNT == 37
    assert config.HEADLESS is True
    assert config.CDP_HEADLESS is True


def test_structured_command_passes_keywords_as_one_argument_and_all_runtime_overrides():
    command = MindSpiderCommand(
        python_executable=Path("python.exe"),
        media_crawler_root=MEDIA_CRAWLER_ROOT,
        platform="wb",
        keywords=("Acme new product", "ACME feedback"),
        login_type="cookie",
        save_data_option="db",
        max_notes=50,
        headless=True,
        get_comments=True,
        cookie="session=secret",
    )

    argv = command.argv()

    assert argv[1] == "structured_entry.py"
    assert argv[argv.index("--keywords") + 1] == "Acme new product,ACME feedback"
    assert argv[argv.index("--max_notes") + 1] == "50"
    assert argv[argv.index("--headless") + 1] == "true"
    assert argv[argv.index("--get_comment") + 1] == "true"
    assert "base_config.py" not in " ".join(argv)
    assert "db_config.py" not in " ".join(argv)


def test_database_credentials_are_passed_only_in_child_environment():
    command = MindSpiderCommand(
        python_executable=Path("python.exe"),
        media_crawler_root=MEDIA_CRAWLER_ROOT,
        platform="wb",
        keywords=("Acme",),
        login_type="qrcode",
        save_data_option="db",
        max_notes=10,
        headless=False,
        get_comments=False,
        database_environment={
            "MINDSPIDER_DB_HOST": "db.internal",
            "MINDSPIDER_DB_USER": "crawler",
            "MINDSPIDER_DB_PASSWORD": "top-secret",
            "MINDSPIDER_DB_NAME": "BettaFishDB",
            "MINDSPIDER_DB_PORT": "3306",
        },
    )

    assert "top-secret" not in " ".join(command.argv())
    assert command.child_environment()["MINDSPIDER_DB_PASSWORD"] == "top-secret"


def test_command_log_redacts_cookie_but_keeps_operational_arguments():
    argv = ["python", "main.py", "--platform", "wb", "--cookies", "session=secret"]

    safe = redact_command(argv)

    assert "session=secret" not in safe
    assert "<redacted>" in safe
    assert "--platform wb" in safe


@pytest.mark.parametrize(
    "keywords",
    [(), ("valid", "contains,comma"), ("x" * 201,)],
)
def test_command_rejects_empty_or_ambiguous_keywords(keywords):
    command = MindSpiderCommand(
        python_executable=Path("python.exe"),
        media_crawler_root=MEDIA_CRAWLER_ROOT,
        platform="wb",
        keywords=keywords,
        login_type="qrcode",
        save_data_option="sqlite",
        max_notes=10,
        headless=False,
        get_comments=False,
    )

    with pytest.raises(InvalidCrawlRequest) as exc_info:
        command.argv()

    assert exc_info.value.code == "INVALID_QUERY_CONTRACT"
