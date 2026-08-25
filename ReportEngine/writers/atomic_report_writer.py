"""Atomically publish validated report HTML."""

import hashlib
import os
from pathlib import Path
import tempfile
from typing import Callable

from ReportEngine.errors import ReportEngineError


class AtomicReportWriter:
    """Write only HTML that passes validation before and after disk persistence."""

    def __init__(self, validate: Callable[[str], None]) -> None:
        self._validate = validate

    def publish(self, html_text: str, destination: Path) -> str:
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._validate(html_text)
        digest = self._digest(html_text)
        temporary_path = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(destination.parent),
                prefix=".{0}.".format(destination.name),
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(html_text)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())

            reread_html = temporary_path.read_text(encoding="utf-8")
            self._validate(reread_html)
            if self._digest(reread_html) != digest:
                raise ReportEngineError(
                    "HTML_ASSEMBLY_INVALID", "report changed before publication"
                )

            os.replace(str(temporary_path), str(destination))
            return digest
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink()
                except FileNotFoundError:
                    pass

    @staticmethod
    def _digest(html_text: str) -> str:
        return hashlib.sha256(html_text.encode("utf-8")).hexdigest()
