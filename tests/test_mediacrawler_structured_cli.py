import asyncio
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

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
                "--get_media",
                "false",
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
    assert config.ENABLE_GET_MEIDAS is False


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
        get_media=False,
        cookie="session=secret",
    )

    argv = command.argv()

    assert argv[1] == "structured_entry.py"
    assert argv[argv.index("--keywords") + 1] == "Acme new product,ACME feedback"
    assert argv[argv.index("--max_notes") + 1] == "50"
    assert argv[argv.index("--headless") + 1] == "true"
    assert argv[argv.index("--get_comment") + 1] == "true"
    assert argv[argv.index("--get_media") + 1] == "false"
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
        allow_interactive_login=True,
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
    assert "MINDSPIDER_ALLOW_INTERACTIVE_LOGIN" not in " ".join(command.argv())
    assert command.child_environment()["MINDSPIDER_ALLOW_INTERACTIVE_LOGIN"] == "true"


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


def test_structured_entry_writes_only_approved_outcome_fields(tmp_path):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("structured_entry")
    output = tmp_path / "outcome.json"

    module.write_platform_outcome(
        output,
        {
            "version": 1,
            "login_state": "authenticated",
            "fetch_state": "failed",
            "fetch_source": "api",
            "response_class": "PLATFORM_SCHEMA_CHANGED",
            "error_code": "PLATFORM_SCHEMA_CHANGED",
            "probe_reason": "schema_changed",
        },
    )

    assert json.loads(output.read_text(encoding="utf-8")) == {
        "version": 1,
        "login_state": "authenticated",
        "fetch_state": "failed",
        "fetch_source": "api",
        "response_class": "PLATFORM_SCHEMA_CHANGED",
        "error_code": "PLATFORM_SCHEMA_CHANGED",
        "probe_reason": "schema_changed",
    }

    with pytest.raises(ValueError):
        module.write_platform_outcome(output, {"fetch_state": "failed", "token": "secret"})


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            type("VerificationRequired", (RuntimeError,), {})("secret-user-content"),
            (
                "verification_required",
                "browser",
                "PLATFORM_VERIFICATION_REQUIRED",
            ),
        ),
        (
            type("ResponseSchemaChanged", (RuntimeError,), {})("shape"),
            ("failed", "api", "PLATFORM_SCHEMA_CHANGED"),
        ),
        (
            type("IPBlockError", (RuntimeError,), {})("blocked"),
            ("rate_limited", "api", "PLATFORM_RATE_LIMITED"),
        ),
        (
            type(
                "PlatformResponseError",
                (RuntimeError,),
                {"response_class": "PLATFORM_API_SOFT_BLOCK"},
            )("soft block"),
            ("failed", "browser", "PLATFORM_API_SOFT_BLOCK"),
        ),
    ],
)
def test_structured_entry_classifies_child_exceptions_without_message_payload(
    error, expected
):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("structured_entry")

    outcome = module._failed_outcome(error)

    assert (
        outcome["fetch_state"],
        outcome["fetch_source"],
        outcome["response_class"],
    ) == expected
    assert set(outcome) == {
        "version",
        "login_state",
        "fetch_state",
        "fetch_source",
        "response_class",
        "error_code",
        "probe_reason",
    }
    assert str(error) not in json.dumps(outcome)


@pytest.mark.parametrize("failing_step", ["writer", "cleanup"])
def test_structured_entry_preserves_platform_error_when_finalization_fails(
    monkeypatch, tmp_path, failing_step
):
    root = str(MEDIA_CRAWLER_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    module = importlib.import_module("structured_entry")
    verification_error = type("VerificationRequired", (RuntimeError,), {})

    async def fail_crawl():
        raise verification_error("sensitive verification payload")

    def cleanup():
        if failing_step == "cleanup":
            raise RuntimeError("cleanup failed")

    fake_main = SimpleNamespace(main=fail_crawl, cleanup=cleanup, crawler=None)
    monkeypatch.setitem(sys.modules, "main", fake_main)
    monkeypatch.setenv("MINDSPIDER_OUTCOME_PATH", str(tmp_path / "outcome.json"))
    if failing_step == "writer":
        monkeypatch.setattr(
            module,
            "write_platform_outcome",
            lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("write failed")),
        )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        with pytest.raises(verification_error):
            module.run()
    finally:
        loop.close()
        asyncio.set_event_loop(None)
