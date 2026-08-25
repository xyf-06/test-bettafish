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
        html_bytes = html_text.encode("utf-8")
        digest = self._digest(html_bytes)
        temporary_path = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=str(destination.parent),
                prefix=".{0}.".format(destination.name),
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(html_bytes)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())

            reread_bytes = temporary_path.read_bytes()
            try:
                reread_html = reread_bytes.decode("utf-8")
            except UnicodeDecodeError:
                raise ReportEngineError(
                    "HTML_ASSEMBLY_INVALID", "report is not valid UTF-8"
                )
            self._validate(reread_html)
            if self._digest(reread_bytes) != digest:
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
    def _digest(html_bytes: bytes) -> str:
        return hashlib.sha256(html_bytes).hexdigest()
