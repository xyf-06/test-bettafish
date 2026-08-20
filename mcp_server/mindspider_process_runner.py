"""Subprocess runner that registers MindSpider ownership before waiting."""

from __future__ import annotations

import os
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from .mindspider_executor import MindSpiderCommand, redact_command
from .mindspider_worker import PlatformProcessResult
from .platform_process_outcome import validate_process_outcome


def _safe_component(value: str) -> str:
    result = "".join(character if character.isalnum() or character in "-_" else "_" for character in str(value))
    return result[:100] or "unknown"


class MindSpiderProcessRunner:
    def __init__(
        self,
        supervisor: Any,
        *,
        inspector: Any,
        popen_factory=subprocess.Popen,
        logs_root: Path,
        base_environment: Optional[Mapping[str, str]] = None,
        job_manager: Optional[Any] = None,
    ):
        self.supervisor = supervisor
        self.inspector = inspector
        self.popen_factory = popen_factory
        self.logs_root = Path(logs_root)
        self.base_environment = dict(os.environ if base_environment is None else base_environment)
        self.job_manager = job_manager

    def run(self, command: MindSpiderCommand, *, timeout_sec: int, crawl_id: str):
        argv = command.argv()
        log_path = self._log_path(crawl_id, command.platform)
        outcome_path = log_path.with_suffix(".outcome.json")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        child_environment = dict(self.base_environment)
        child_environment.update(command.child_environment())
        child_environment["MINDSPIDER_OUTCOME_PATH"] = str(outcome_path)
        popen_options = {
            "cwd": str(command.media_crawler_root),
            "env": child_environment,
            "text": True,
        }
        if os.name == "nt":
            popen_options["creationflags"] = subprocess.CREATE_NO_WINDOW
        with log_path.open("w", encoding="utf-8") as log_file:
            log_file.write(f"command: {redact_command(argv)}\n")
            log_file.flush()
            process = self.popen_factory(
                argv,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                **popen_options,
            )
            identity = self.inspector.inspect(process.pid)
            if identity is None:
                process.kill()
                raise RuntimeError(f"Could not verify process identity for PID {process.pid}")
            if self.job_manager is not None:
                self.job_manager.assign(crawl_id, process.pid)
            self.supervisor.register(
                crawl_id,
                command.platform,
                identity,
                "owned",
                "crawler",
            )
            try:
                return_code = process.wait(timeout=max(1, int(timeout_sec)))
            except subprocess.TimeoutExpired:
                self.supervisor.cancel_crawl(crawl_id)
                raise
            self.supervisor.mark_exited(crawl_id, command.platform, process.pid)
        error = "MindSpider process failed" if return_code else None
        outcome = self._read_outcome(outcome_path)
        if outcome is not None:
            successful = outcome["fetch_state"] in {"completed", "empty"}
            if successful != (int(return_code) == 0):
                outcome = None
        return PlatformProcessResult(
            return_code=int(return_code),
            error=error,
            log_path=str(log_path),
            outcome=outcome,
        )

    def cancel(self, crawl_id: str):
        return self.supervisor.cancel_crawl(crawl_id)

    def verify_process_cleanup(self, crawl_id: str):
        return self.supervisor.verify_crawl_exited(crawl_id)

    def _log_path(self, crawl_id: str, platform: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        return (
            self.logs_root
            / _safe_component(crawl_id)
            / f"{_safe_component(platform)}-{stamp}.log"
        )

    @staticmethod
    def _read_tail(path: Path, maximum: int = 4000) -> str:
        data = path.read_bytes()
        return data[-maximum:].decode("utf-8", errors="replace")

    @staticmethod
    def _read_outcome(path: Path, maximum: int = 4096):
        try:
            data = path.read_bytes()
            if len(data) > maximum:
                return None
            return validate_process_outcome(json.loads(data.decode("utf-8")))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
