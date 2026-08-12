"""Application service for structured crawl MCP tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from .crawl_contracts import require_crawl_id, parse_start_crawl_request, validate_platform
from .crawl_job_store import CrawlJobStore
from .error_codes import LOGIN_INDETERMINATE, PROCESS_CLEANUP_FAILED, InvalidCrawlRequest


PUBLIC_LOGIN_STATES = frozenset({"authenticated", "unauthenticated", "indeterminate"})


class NoBrowserExecutor:
    def start(self, crawl_id, contract, options):
        return None

    def cancel(self, crawl_id):
        return None


class IndeterminateLoginProbe:
    def check(self, platform):
        return "indeterminate"


class UnconfiguredEvidenceRepository:
    def query(self, **filters):
        return []


class CrawlService:
    def __init__(
        self,
        store: CrawlJobStore,
        *,
        executor: Optional[Any] = None,
        login_probe: Optional[Any] = None,
        evidence_repository: Optional[Any] = None,
    ):
        self.store = store
        self.executor = executor or NoBrowserExecutor()
        self.login_probe = login_probe or IndeterminateLoginProbe()
        self.evidence_repository = evidence_repository or UnconfiguredEvidenceRepository()

    def start_crawl(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        contract, options = parse_start_crawl_request(arguments)
        created = self.store.create_crawl(contract)
        self.executor.start(created["crawl_id"], contract, options)
        return {
            "job_id": created["job_id"],
            "crawl_id": created["crawl_id"],
            "contract_id": created["contract_id"],
            "status": created["status"],
            "platforms": [row["platform"] for row in created["platforms"]],
        }

    def get_crawl_status(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        return self.store.get_crawl(require_crawl_id(arguments))

    def check_platform_login(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        platform = validate_platform((arguments or {}).get("platform"))
        state = str(self.login_probe.check(platform) or "indeterminate")
        if state not in PUBLIC_LOGIN_STATES:
            raise InvalidCrawlRequest(
                LOGIN_INDETERMINATE,
                f"Login probe returned an unsupported state for {platform}",
            )
        return {"platform": platform, "login_state": state}

    def query_crawl_evidence(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        crawl_id = require_crawl_id(arguments)
        self.store.get_crawl(crawl_id)
        platform = arguments.get("platform")
        if platform is not None:
            platform = validate_platform(platform)
        limit = min(500, max(1, int(arguments.get("limit", 100))))
        offset = max(0, int(arguments.get("offset", 0)))
        filters = {
            "crawl_id": crawl_id,
            "platform": platform,
            "accepted": arguments.get("accepted"),
            "content_type": arguments.get("content_type"),
            "limit": limit,
            "offset": offset,
        }
        items = self.evidence_repository.query(**filters)
        return {"crawl_id": crawl_id, "items": list(items), "limit": limit, "offset": offset}

    def cancel_job(self, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        crawl_id = require_crawl_id(arguments)
        newly_requested = self.store.request_cancellation(crawl_id)
        cleanup = None
        if newly_requested:
            cleanup = self.executor.cancel(crawl_id)
            if cleanup and (cleanup.get("failed") or cleanup.get("mismatched")):
                raise InvalidCrawlRequest(
                    PROCESS_CLEANUP_FAILED,
                    f"Process cleanup could not be verified for {crawl_id}",
                )
        return {
            "crawl_id": crawl_id,
            "cancellation_requested": True,
            "already_requested": not newly_requested,
            "cleanup": cleanup,
        }


def default_crawl_service(project_root: Path) -> CrawlService:
    from .runtime_factory import build_crawl_service

    return build_crawl_service(project_root)
