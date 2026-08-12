from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from mcp_server.crawl_service import (
    IndeterminateLoginProbe,
    NoBrowserExecutor,
    UnconfiguredEvidenceRepository,
)
from mcp_server.error_codes import StructuredCrawlError
from mcp_server.runtime_factory import RuntimeDependencies, build_crawl_service


class AuthenticatedProbe:
    def check(self, platform):
        return "authenticated"


class RecordingRunner:
    def run(self, command, *, timeout_sec, crawl_id):
        raise AssertionError("the composition test must not launch MindSpider")

    def cancel(self, crawl_id):
        return {"terminated": [], "borrowed": [], "mismatched": [], "failed": []}


def _content_engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'content.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(
            text(
                """CREATE TABLE weibo_note (
                    note_id TEXT PRIMARY KEY,
                    content TEXT,
                    note_url TEXT,
                    source_keyword TEXT,
                    add_ts INTEGER
                )"""
            )
        )
    return engine


def test_disabled_runtime_fails_explicitly_without_creating_fake_crawl(tmp_path):
    with pytest.raises(StructuredCrawlError, match="disabled"):
        build_crawl_service(tmp_path, environment={"ENABLE_STRUCTURED_CRAWL": "false"})

    assert not (tmp_path / ".bettafish" / "crawl_jobs.sqlite3").exists()


def test_enabled_runtime_wires_real_executor_probe_and_evidence_repository(tmp_path):
    service = build_crawl_service(
        tmp_path,
        environment={"ENABLE_STRUCTURED_CRAWL": "true"},
        dependencies=RuntimeDependencies(
            content_engine=_content_engine(tmp_path),
            login_probe=AuthenticatedProbe(),
            process_runner=RecordingRunner(),
            python_executable=Path("python.exe"),
        ),
    )

    assert not isinstance(service.executor, NoBrowserExecutor)
    assert not isinstance(service.login_probe, IndeterminateLoginProbe)
    assert not isinstance(service.evidence_repository, UnconfiguredEvidenceRepository)
    assert service.executor.evidence_verifier.repository is service.evidence_repository
    assert service.executor.report_publisher.evidence_repository is service.evidence_repository
