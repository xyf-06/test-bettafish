import importlib.util
from pathlib import Path


ENTRY_PATH = (
    Path(__file__).parent.parent
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
    / "structured_entry.py"
)


def _load_entry_module():
    spec = importlib.util.spec_from_file_location("structured_entry_under_test", ENTRY_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_database_overrides_are_bounded_and_do_not_include_unrelated_environment():
    entry = _load_entry_module()

    result = entry.read_database_environment(
        {
            "MINDSPIDER_DB_HOST": "db.internal",
            "MINDSPIDER_DB_USER": "crawler",
            "MINDSPIDER_DB_PASSWORD": "top-secret",
            "MINDSPIDER_DB_NAME": "BettaFishDB",
            "MINDSPIDER_DB_PORT": "3306",
            "UNRELATED_SECRET": "must-not-pass",
        }
    )

    assert result == {
        "host": "db.internal",
        "user": "crawler",
        "password": "top-secret",
        "db_name": "BettaFishDB",
        "port": 3306,
    }


def test_database_overrides_reject_invalid_port_without_importing_crawler():
    entry = _load_entry_module()

    try:
        entry.read_database_environment({"MINDSPIDER_DB_PORT": "not-a-port"})
    except ValueError as exc:
        assert "MINDSPIDER_DB_PORT" in str(exc)
    else:
        raise AssertionError("invalid database port was accepted")
