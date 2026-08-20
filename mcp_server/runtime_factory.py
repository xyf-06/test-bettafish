"""Composition root for the structured crawl MCP runtime."""

from __future__ import annotations

import os
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import quote_plus

from sqlalchemy import create_engine

from .crawl_audit import CrawlAuditLog
from .crawl_job_store import CrawlJobStore
from .crawl_service import CrawlService
from .error_codes import CRAWLER_PROCESS_FAILED, StructuredCrawlError
from .mindspider_process_runner import MindSpiderProcessRunner
from .mindspider_worker import MindSpiderBackgroundExecutor
from .process_supervisor import ProcessSupervisor, PsutilProcessInspector, PsutilTreeTerminator
from .platform_login import PlatformLoginCoordinator
from .sqlalchemy_evidence import SqlAlchemyEvidenceRepository, SqlAlchemyEvidenceVerifier
from .windows_job_object import WindowsJobObjectManager
from .crawl_reports import StructuredCrawlReportService
from .structured_crawl_config import StructuredCrawlFlags, threshold_actions


_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class RuntimeDependencies:
    content_engine: Optional[Any] = None
    login_probe: Optional[Any] = None
    process_runner: Optional[Any] = None
    python_executable: Optional[Path] = None


class ConfiguredLoginProbe:
    """Return only explicitly configured preflight states.

    Browser-backed interactive probing is coordinated separately. Treating an
    unknown session as authenticated would bypass the login boundary.
    """

    def __init__(self, environment: Mapping[str, str]):
        self.environment = environment

    def check(self, platform: str) -> str:
        value = str(
            self.environment.get(f"MINDSPIDER_{platform.upper()}_LOGIN_STATE", "indeterminate")
        ).strip().lower()
        if value not in {
            "authenticated",
            "unauthenticated",
            "indeterminate",
            "verification_required",
        }:
            return "indeterminate"
        return value


def build_crawl_service(
    project_root: Path,
    *,
    environment: Optional[Mapping[str, str]] = None,
    dependencies: Optional[RuntimeDependencies] = None,
) -> CrawlService:
    environment = dict(os.environ if environment is None else environment)
    flags = StructuredCrawlFlags.from_environment(environment)
    rollout_actions = _rollout_actions(environment)
    if not flags.enable_structured_crawl:
        raise StructuredCrawlError(
            CRAWLER_PROCESS_FAILED,
            "Structured crawl runtime is disabled by ENABLE_STRUCTURED_CRAWL",
        )
    required_flags = {
        "ENABLE_DURABLE_CRAWL_STORE": flags.enable_durable_crawl_store,
        "ENABLE_OWNED_PROCESS_SUPERVISION": flags.enable_owned_process_supervision,
    }
    disabled_guarantees = [name for name, enabled in required_flags.items() if not enabled]
    if disabled_guarantees:
        raise StructuredCrawlError(
            CRAWLER_PROCESS_FAILED,
            "Structured crawl guarantee is disabled: " + ", ".join(disabled_guarantees),
        )

    project_root = Path(project_root).resolve()
    state_root = project_root / ".bettafish"
    store = CrawlJobStore(state_root / "crawl_jobs.sqlite3")
    audit = CrawlAuditLog(state_root / "crawl_audit.jsonl")
    dependencies = dependencies or RuntimeDependencies()

    content_engine = dependencies.content_engine or _content_engine(environment)
    evidence_repository = SqlAlchemyEvidenceRepository(content_engine)
    evidence_repository.initialize_schema()
    evidence_verifier = SqlAlchemyEvidenceVerifier(store, evidence_repository)
    report_publisher = None
    if flags.report_publication_enabled:
        report_publisher = StructuredCrawlReportService(
            store,
            evidence_repository,
            reports_root=state_root / "crawl_reports",
            audit=audit,
            rollout_actions=rollout_actions,
        )

    login_probe = dependencies.login_probe or PlatformLoginCoordinator(
        {
            platform: ConfiguredLoginProbe(environment)
            for platform in ("wb", "zhihu", "bili", "xhs", "dy")
        }
    )
    process_runner = dependencies.process_runner
    if process_runner is None:
        inspector = PsutilProcessInspector()
        supervisor = ProcessSupervisor.sqlite(
            state_root / "crawl_jobs.sqlite3",
            inspector=inspector,
            terminator=PsutilTreeTerminator(),
        )
        process_runner = MindSpiderProcessRunner(
            supervisor,
            inspector=inspector,
            logs_root=state_root / "crawl_logs",
            job_manager=WindowsJobObjectManager() if os.name == "nt" else None,
        )

    executor = MindSpiderBackgroundExecutor(
        store,
        login_probe=login_probe,
        process_runner=process_runner,
        evidence_verifier=evidence_verifier,
        report_publisher=report_publisher,
        audit=audit,
        rollout_actions=rollout_actions,
        database_environment=_mindspider_database_environment(environment),
        python_executable=dependencies.python_executable or Path(sys.executable),
        media_crawler_root=(
            project_root / "MindSpider" / "DeepSentimentCrawling" / "MediaCrawler"
        ),
    )
    return CrawlService(
        store,
        executor=executor,
        login_probe=login_probe,
        evidence_repository=evidence_repository,
        audit=audit,
        rollout_actions=rollout_actions,
    )


def _rollout_actions(environment: Mapping[str, str]) -> Mapping[str, Any]:
    raw = str(environment.get("STRUCTURED_CRAWL_METRICS_JSON") or "").strip()
    if not raw:
        return threshold_actions({})
    try:
        metrics = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StructuredCrawlError(
            CRAWLER_PROCESS_FAILED,
            "STRUCTURED_CRAWL_METRICS_JSON must be valid JSON",
        ) from exc
    if not isinstance(metrics, Mapping):
        raise StructuredCrawlError(
            CRAWLER_PROCESS_FAILED,
            "STRUCTURED_CRAWL_METRICS_JSON must contain a JSON object",
        )
    return threshold_actions(metrics)


def _mindspider_database_environment(environment: Mapping[str, str]) -> Mapping[str, str]:
    names = {
        "DB_HOST": "MINDSPIDER_DB_HOST",
        "DB_USER": "MINDSPIDER_DB_USER",
        "DB_PASSWORD": "MINDSPIDER_DB_PASSWORD",
        "DB_NAME": "MINDSPIDER_DB_NAME",
        "DB_PORT": "MINDSPIDER_DB_PORT",
    }
    return {
        target: str(environment[source])
        for source, target in names.items()
        if environment.get(source) is not None and str(environment[source]) != ""
    }


def _content_engine(environment: Mapping[str, str]):
    explicit_url = str(environment.get("DATABASE_URL") or "").strip()
    if explicit_url:
        return create_engine(_sync_database_url(explicit_url), pool_pre_ping=True)

    dialect = str(environment.get("DB_DIALECT") or "mysql").strip().lower()
    if dialect == "sqlite":
        path = str(environment.get("DB_NAME") or "").strip()
        if not path:
            raise StructuredCrawlError(CRAWLER_PROCESS_FAILED, "DB_NAME is required for SQLite")
        return create_engine(f"sqlite:///{Path(path).expanduser().resolve()}")

    host = str(environment.get("DB_HOST") or "").strip()
    user = str(environment.get("DB_USER") or "").strip()
    password = quote_plus(str(environment.get("DB_PASSWORD") or ""))
    name = str(environment.get("DB_NAME") or "").strip()
    port = str(environment.get("DB_PORT") or (5432 if dialect.startswith("postgres") else 3306))
    if not all((host, user, name)):
        raise StructuredCrawlError(
            CRAWLER_PROCESS_FAILED,
            "Structured crawl content database is not configured",
        )
    if dialect in {"postgres", "postgresql"}:
        url = f"postgresql+psycopg://{quote_plus(user)}:{password}@{host}:{port}/{name}"
    elif dialect == "mysql":
        url = f"mysql+pymysql://{quote_plus(user)}:{password}@{host}:{port}/{name}?charset=utf8mb4"
    else:
        raise StructuredCrawlError(CRAWLER_PROCESS_FAILED, f"Unsupported DB_DIALECT: {dialect}")
    return create_engine(url, pool_pre_ping=True)


def _sync_database_url(url: str) -> str:
    return (
        url.replace("mysql+aiomysql://", "mysql+pymysql://", 1)
        .replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    )
