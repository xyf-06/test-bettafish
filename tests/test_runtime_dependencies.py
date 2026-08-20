import importlib.util
from pathlib import Path


DB_CONFIG_PATH = (
    Path(__file__).parents[1]
    / "MindSpider"
    / "DeepSentimentCrawling"
    / "MediaCrawler"
    / "config"
    / "db_config.py"
)


def _load_db_config():
    spec = importlib.util.spec_from_file_location("db_config_under_test", DB_CONFIG_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_requirements_declares_owned_process_supervision_dependency():
    requirements = (Path(__file__).parents[1] / "requirements.txt").read_text(
        encoding="utf-8"
    )
    declared = {
        line.split("#", 1)[0].strip().lower().split("==", 1)[0].split(">=", 1)[0]
        for line in requirements.splitlines()
        if line.split("#", 1)[0].strip()
    }

    assert "psutil" in declared


def test_mediacrawler_mysql_password_has_no_literal_fallback(monkeypatch):
    monkeypatch.delenv("MYSQL_DB_PWD", raising=False)
    assert _load_db_config().MYSQL_DB_PWD == ""

    monkeypatch.setenv("MYSQL_DB_PWD", "configured-at-runtime")
    assert _load_db_config().MYSQL_DB_PWD == "configured-at-runtime"
