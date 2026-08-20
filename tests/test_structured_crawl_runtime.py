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


@pytest.mark.parametrize(
    "missing_flag",
    ["ENABLE_DURABLE_CRAWL_STORE", "ENABLE_OWNED_PROCESS_SUPERVISION"],
)
def test_runtime_refuses_silent_downgrade_when_required_guarantee_is_off(
    tmp_path, missing_flag
):
    environment = {
        "ENABLE_STRUCTURED_CRAWL": "true",
        "ENABLE_DURABLE_CRAWL_STORE": "true",
        "ENABLE_OWNED_PROCESS_SUPERVISION": "true",
    }
    environment[missing_flag] = "false"

    with pytest.raises(StructuredCrawlError, match=missing_flag):
        build_crawl_service(tmp_path, environment=environment)


def test_enabled_runtime_wires_real_executor_probe_and_evidence_repository(tmp_path):
    service = build_crawl_service(
        tmp_path,
        environment={
            "ENABLE_STRUCTURED_CRAWL": "true",
            "ENABLE_DURABLE_CRAWL_STORE": "true",
            "ENABLE_OWNED_PROCESS_SUPERVISION": "true",
            "ENABLE_STRUCTURED_INSIGHT_EVIDENCE": "true",
        },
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


def test_shadow_runtime_verifies_evidence_but_does_not_publish_reports(tmp_path):
    service = build_crawl_service(
        tmp_path,
        environment={
            "ENABLE_STRUCTURED_CRAWL": "true",
            "ENABLE_DURABLE_CRAWL_STORE": "true",
            "ENABLE_OWNED_PROCESS_SUPERVISION": "true",
            "ENABLE_STRUCTURED_INSIGHT_EVIDENCE": "true",
            "STRUCTURED_CRAWL_SHADOW_MODE": "true",
        },
        dependencies=RuntimeDependencies(
            content_engine=_content_engine(tmp_path),
            login_probe=AuthenticatedProbe(),
            process_runner=RecordingRunner(),
            python_executable=Path("python.exe"),
        ),
    )

    assert service.executor.evidence_verifier.repository is service.evidence_repository
    assert service.executor.report_publisher is None


def test_runtime_maps_only_database_settings_for_owned_crawler_children(tmp_path):
    service = build_crawl_service(
        tmp_path,
        environment={
            "ENABLE_STRUCTURED_CRAWL": "true",
            "ENABLE_DURABLE_CRAWL_STORE": "true",
            "ENABLE_OWNED_PROCESS_SUPERVISION": "true",
            "DB_HOST": "db.internal",
            "DB_USER": "crawler",
            "DB_PASSWORD": "top-secret",
            "DB_NAME": "BettaFishDB",
            "DB_PORT": "3306",
            "UNRELATED_SECRET": "must-not-propagate",
        },
        dependencies=RuntimeDependencies(
            content_engine=_content_engine(tmp_path),
            login_probe=AuthenticatedProbe(),
            process_runner=RecordingRunner(),
            python_executable=Path("python.exe"),
        ),
    )

    assert service.executor.database_environment == {
        "MINDSPIDER_DB_HOST": "db.internal",
        "MINDSPIDER_DB_USER": "crawler",
        "MINDSPIDER_DB_PASSWORD": "top-secret",
        "MINDSPIDER_DB_NAME": "BettaFishDB",
        "MINDSPIDER_DB_PORT": "3306",
    }
    assert "UNRELATED_SECRET" not in service.executor.database_environment


def test_runtime_rejects_invalid_rollout_metrics_json(tmp_path):
    with pytest.raises(StructuredCrawlError, match="STRUCTURED_CRAWL_METRICS_JSON"):
        build_crawl_service(
            tmp_path,
            environment={
                "ENABLE_STRUCTURED_CRAWL": "true",
                "ENABLE_DURABLE_CRAWL_STORE": "true",
                "ENABLE_OWNED_PROCESS_SUPERVISION": "true",
                "STRUCTURED_CRAWL_METRICS_JSON": "not-json",
            },
        )
