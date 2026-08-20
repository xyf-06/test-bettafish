import os
import subprocess
import sys


def test_insight_agent_imports_in_clean_python_process():
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [sys.executable, "-c", "import InsightEngine.agent"],
        cwd=os.getcwd(),
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_insight_config_import_has_no_pydantic_deprecation_warning():
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import warnings; "
                "from pydantic.warnings import PydanticDeprecatedSince20; "
                "warnings.simplefilter('error', PydanticDeprecatedSince20); "
                "import InsightEngine.utils.config"
            ),
        ],
        cwd=os.getcwd(),
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
