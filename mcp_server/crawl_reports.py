"""Deterministic reports bound to one structured crawl and its accepted evidence."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .error_codes import (
    NO_RELEVANT_EVIDENCE,
    REPORT_OWNERSHIP_FAILED,
    StructuredCrawlError,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class StructuredCrawlReportService:
    def __init__(
        self,
        store,
        evidence_repository,
        *,
        reports_root: Path,
        audit=None,
        rollout_actions=None,
    ):
        self.store = store
        self.evidence_repository = evidence_repository
        self.reports_root = Path(reports_root).resolve()
        self.audit = audit
        self.rollout_actions = dict(rollout_actions or {})

    def publish(self, crawl_id: str):
        if self.rollout_actions.get("block_report_publication"):
            if self.audit is not None:
                self.audit.record(
                    "rollout_blocked",
                    crawl_id=crawl_id,
                    operation="publish_report",
                    result="blocked",
                )
            raise StructuredCrawlError(
                REPORT_OWNERSHIP_FAILED,
                "Structured report publication is blocked by rollout thresholds",
            )
        snapshot = self.store.get_crawl(crawl_id)
        evidence = self.evidence_repository.query(
            crawl_id=crawl_id,
            accepted=True,
            platform=None,
            content_type=None,
            limit=500,
            offset=0,
        )
        if not evidence:
            raise StructuredCrawlError(
                NO_RELEVANT_EVIDENCE,
                f"No accepted evidence belongs to {crawl_id}",
            )
        for item in evidence:
            if (
                item.get("crawl_id") != crawl_id
                or item.get("job_id") != snapshot["job_id"]
                or item.get("contract_id") != snapshot["contract_id"]
                or not item.get("accepted")
                or not str(item.get("query_keyword") or "").strip()
                or not str(item.get("fetch_source") or "").strip()
                or not str(item.get("fetched_at") or "").strip()
                or not str(item.get("source_url") or "").strip()
            ):
                raise StructuredCrawlError(
                    REPORT_OWNERSHIP_FAILED,
                    f"Evidence does not belong to {crawl_id}",
                )

        evidence = [
            {**item, "fetch_source": str(item.get("fetch_source") or "api")}
            for item in evidence
        ]
        generated_at = _now_iso()
        evidence_ids = sorted(str(item["evidence_id"]) for item in evidence)
        metadata = {
            "job_id": snapshot["job_id"],
            "crawl_id": crawl_id,
            "contract_id": snapshot["contract_id"],
            "evidence_ids": evidence_ids,
            "generated_at": generated_at,
        }
        content = self._format(metadata, evidence)
        self.reports_root.mkdir(parents=True, exist_ok=True)
        path = self._contained_path(f"{crawl_id}.md")
        temporary = path.with_suffix(".md.tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
        binding = self.store.bind_report(
            crawl_id,
            job_id=metadata["job_id"],
            contract_id=metadata["contract_id"],
            report_path=path.relative_to(self.reports_root).as_posix(),
            evidence_ids=evidence_ids,
            generated_at=generated_at,
        )
        if self.audit is not None:
            self.audit.record(
                "report_bound",
                job_id=metadata["job_id"],
                crawl_id=crawl_id,
                contract_id=metadata["contract_id"],
                evidence_count=len(evidence_ids),
                report_path=binding["report_path"],
            )
        return binding

    def read(self, crawl_id: str):
        binding = self.store.get_report_binding(crawl_id)
        if binding is None:
            raise StructuredCrawlError(
                REPORT_OWNERSHIP_FAILED,
                f"No report is bound to {crawl_id}",
            )
        path = self._contained_path(binding["report_path"])
        try:
            content = path.read_text(encoding="utf-8")
            metadata = json.loads(content.splitlines()[1].removeprefix("metadata: "))
        except (OSError, IndexError, json.JSONDecodeError) as exc:
            raise StructuredCrawlError(
                REPORT_OWNERSHIP_FAILED, f"Bound report is unreadable for {crawl_id}"
            ) from exc
        expected = {
            key: binding[key]
            for key in ("job_id", "crawl_id", "contract_id", "evidence_ids", "generated_at")
        }
        if metadata != expected:
            raise StructuredCrawlError(
                REPORT_OWNERSHIP_FAILED,
                f"Bound report metadata does not match {crawl_id}",
            )
        return {**binding, "content": content}

    def _contained_path(self, relative: str) -> Path:
        path = (self.reports_root / str(relative)).resolve()
        if path != self.reports_root and self.reports_root not in path.parents:
            raise StructuredCrawlError(
                REPORT_OWNERSHIP_FAILED, "Report path is outside structured report root"
            )
        return path

    @staticmethod
    def _format(metadata, evidence) -> str:
        platforms = Counter(str(item["platform"]) for item in evidence)
        sources = Counter(str(item.get("fetch_source") or "api") for item in evidence)
        lines = [
            "<!-- bettafish-structured-crawl-report -->",
            "metadata: " + json.dumps(metadata, ensure_ascii=False, sort_keys=True),
            "",
            "# 结构化实时舆情证据报告",
            "",
            f"当前任务有效证据总数：{len(evidence)}",
            "",
            "## 平台证据计数",
            "",
        ]
        lines.extend(f"- {platform}: {count}" for platform, count in sorted(platforms.items()))
        lines.extend(["", "## Evidence fetch sources", ""])
        lines.extend(f"- {source}: {count}" for source, count in sorted(sources.items()))
        lines.extend(["", "## 原始证据", ""])
        by_id = {str(item["evidence_id"]): item for item in evidence}
        for index, evidence_id in enumerate(metadata["evidence_ids"], 1):
            item = by_id[evidence_id]
            lines.extend(
                [
                    f"### [E{index}] {item.get('title') or item.get('source_id')}",
                    "",
                    str(item.get("content") or ""),
                    "",
                    f"来源：{item.get('source_url')}",
                    f"证据ID：{evidence_id}",
                    "",
                ]
            )
        return "\n".join(lines)
