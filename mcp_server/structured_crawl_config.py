"""Typed feature flags and rollout thresholds for structured crawling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def _enabled(environment: Mapping[str, str], name: str) -> bool:
    return str(environment.get(name, "false")).strip().lower() in _TRUE_VALUES


@dataclass(frozen=True)
class StructuredCrawlFlags:
    enable_structured_crawl: bool = False
    enable_structured_insight_evidence: bool = False
    enable_durable_crawl_store: bool = False
    enable_owned_process_supervision: bool = False
    shadow_mode: bool = False

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]):
        return cls(
            enable_structured_crawl=_enabled(environment, "ENABLE_STRUCTURED_CRAWL"),
            enable_structured_insight_evidence=_enabled(
                environment, "ENABLE_STRUCTURED_INSIGHT_EVIDENCE"
            ),
            enable_durable_crawl_store=_enabled(environment, "ENABLE_DURABLE_CRAWL_STORE"),
            enable_owned_process_supervision=_enabled(
                environment, "ENABLE_OWNED_PROCESS_SUPERVISION"
            ),
            shadow_mode=_enabled(environment, "STRUCTURED_CRAWL_SHADOW_MODE"),
        )

    @property
    def report_publication_enabled(self) -> bool:
        return self.enable_structured_insight_evidence and not self.shadow_mode


def threshold_actions(metrics: Mapping[str, Any]) -> dict:
    ownership_stop = bool(
        int(metrics.get("contract_mismatch_count", 0)) >= 1
        or int(metrics.get("report_ownership_error_count", 0)) >= 1
        or int(metrics.get("no_evidence_report_count", 0)) >= 1
    )
    evidence_stop = float(metrics.get("evidence_link_failure_rate", 0.0)) > 0.02
    worker_stop = float(metrics.get("worker_lost_rate", 0.0)) > 0.05
    platform_rates = metrics.get("platform_timeout_rate") or {}
    circuit_break = sorted(
        platform for platform, rate in platform_rates.items() if float(rate) > 0.30
    )
    disable_forced_cleanup = int(
        metrics.get("non_owned_termination_attempt_count", 0)
    ) >= 1
    disable_automatic_force_kill = int(
        metrics.get("owned_process_residual_jobs_15m", 0)
    ) >= 2
    return {
        "block_report_publication": ownership_stop,
        "pause_new_structured_tasks": evidence_stop or worker_stop,
        "circuit_break_platforms": circuit_break,
        "disable_forced_cleanup": disable_forced_cleanup,
        "disable_automatic_force_kill": disable_automatic_force_kill,
        "allow_legacy_evidence_fallback": False,
    }
