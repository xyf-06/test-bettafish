from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from .models import AuditResult, Claim, EvidenceRecord, PipelineResult


PUBLIC_REACTION_TERMS = ("大众反应", "大众反馈", "反馈", "舆情", "口碑", "评论", "评价")


class EvidencePipeline:
    def __init__(
        self,
        *,
        store,
        official_collector,
        web_collector,
        normalizer,
        extractor,
        verifier,
        composer,
        auditor,
    ):
        self.store = store
        self.official_collector = official_collector
        self.web_collector = web_collector
        self.normalizer = normalizer
        self.extractor = extractor
        self.verifier = verifier
        self.composer = composer
        self.auditor = auditor

    def run(
        self,
        query: str,
        research_questions: list[str],
        state: Any | None = None,
        llm_metadata: list[dict[str, Any]] | None = None,
    ) -> PipelineResult:
        warnings: list[str] = []
        sections = self._section_plan(research_questions)
        official_rows = self._collect_safely(
            "official",
            lambda: self.official_collector.collect(
                f"{query} official source features specifications announcement",
                max_results=10,
            ),
            warnings,
        )
        raw_rows = self._tag_rows(official_rows, "shared", "共享官方证据")
        for section in sections:
            question_text = section["question"]
            media_rows = self._collect_safely(
                    "media",
                    lambda question_text=question_text: self.web_collector.collect_media(
                        f"{query} {question_text}",
                        max_results=20,
                    ),
                    warnings,
                )
            raw_rows.extend(self._tag_rows(media_rows, section["section_id"], section["title"]))
            discussion_rows = self._collect_safely(
                    "public_discussion",
                    lambda question_text=question_text: self.web_collector.collect_public_discussion(
                        f"{query} {question_text} 评论 讨论",
                        per_platform=10,
                    ),
                    warnings,
                )
            raw_rows.extend(
                self._tag_rows(discussion_rows, section["section_id"], section["title"])
            )

        evidence = self.normalizer.normalize_many(raw_rows)
        self.store.write_evidence(evidence)

        proposed: list[Claim] = []
        seen_claims: set[tuple[str, tuple[str, ...]]] = set()
        for section in sections:
            scoped = [
                item
                for item in evidence
                if (
                    (item.metadata or {}).get("section_id")
                    in {"shared", section["section_id"]}
                    or section["section_id"]
                    in ((item.metadata or {}).get("section_ids") or [])
                )
            ]
            extracted = self.extractor.extract(
                f"{query}\n当前章节：{section['title']}\n研究问题：{section['question']}",
                scoped,
            )
            for claim in extracted:
                signature = (claim.statement, tuple(claim.evidence_ids))
                if signature in seen_claims:
                    continue
                seen_claims.add(signature)
                metadata = dict(claim.metadata or {})
                metadata.update(
                    {
                        "section_id": section["section_id"],
                        "section_title": section["title"],
                    }
                )
                proposed.append(
                    replace(
                        claim,
                        claim_id=f"cl_{len(proposed) + 1:04d}",
                        metadata=metadata,
                    )
                )
        claims = self.verifier.verify_all(proposed, evidence)
        self.store.write_claims(claims)

        extractor_warnings = list(getattr(self.extractor, "warnings", []))
        quality_status, warnings = self.assess_quality(
            claims,
            evidence,
            warnings + extractor_warnings,
            query,
        )
        report = self.composer.compose(
            query, claims, evidence, quality_status, warnings, sections=sections
        )
        audit = self.auditor.audit(report, query, claims, evidence)
        if not audit.passed:
            quality_status = "rejected"
            warnings = warnings + [item.message for item in audit.issues]
            report = self.composer.compose(
                query, [], evidence, quality_status, warnings, sections=sections
            )

        collected_llm_metadata = list(llm_metadata or []) + list(
            getattr(self.extractor, "response_metadata", [])
        )
        self.store.write_validation(
            audit, quality_status, warnings, llm_metadata=collected_llm_metadata
        )
        report_path = self.store.write_report(report)
        state_path = None
        if state is not None:
            state_path = str(Path(self.store.write_state(state)).resolve())

        return PipelineResult(
            report=report,
            report_path=str(Path(report_path).resolve()),
            artifact_dir=str(Path(self.store.artifact_dir).resolve()),
            evidence_path=str(Path(self.store.evidence_path).resolve()),
            claims_path=str(Path(self.store.claims_path).resolve()),
            validation_path=str(Path(self.store.validation_path).resolve()),
            quality_status=quality_status,
            warnings=warnings,
            state_path=state_path,
        )

    def _section_plan(self, questions: list[Any]) -> list[dict[str, str]]:
        sections: list[dict[str, str]] = []
        for index, raw in enumerate(questions, 1):
            if isinstance(raw, dict):
                title = str(raw.get("title") or f"章节 {index}").strip()
                question = str(raw.get("question") or raw.get("content") or title).strip()
            else:
                question = str(raw).strip()
                title = question.split(":", 1)[0].strip() or f"章节 {index}"
            sections.append(
                {
                    "section_id": f"sec_{index:02d}",
                    "title": title,
                    "question": question or title,
                }
            )
        return sections or [
            {"section_id": "sec_01", "title": "主题事实核验", "question": "核验主题事实"}
        ]

    def _tag_rows(
        self, rows: list[dict[str, Any]], section_id: str, section_title: str
    ) -> list[dict[str, Any]]:
        tagged: list[dict[str, Any]] = []
        for row in rows:
            value = dict(row)
            metadata = dict(value.get("metadata") or {})
            metadata.update({"section_id": section_id, "section_title": section_title})
            value["metadata"] = metadata
            tagged.append(value)
        return tagged

    def _collect_safely(
        self,
        name: str,
        operation: Callable[[], list[dict[str, Any]]],
        warnings: list[str],
    ) -> list[dict[str, Any]]:
        try:
            rows = list(operation())
        except Exception as exc:
            warning = f"{name} collector failed: {type(exc).__name__}"
            warnings.append(warning)
            self.store.append_event(
                {"collector": name, "status": "failed", "error_type": type(exc).__name__}
            )
            return []
        self.store.append_event(
            {"collector": name, "status": "completed", "record_count": len(rows)}
        )
        return rows

    def assess_quality(
        self,
        claims: list[Claim],
        evidence: list[EvidenceRecord],
        warnings: list[str],
        query: str,
    ) -> tuple[str, list[str]]:
        quality_warnings = list(warnings)
        verified = [claim for claim in claims if claim.status == "verified"]
        requested_public_reaction = any(term in query for term in PUBLIC_REACTION_TERMS)
        has_public_reaction = any(
            claim.category in {"public_reaction", "public_feedback"}
            for claim in verified
        )
        if requested_public_reaction and not has_public_reaction:
            quality_warnings.append("public reaction threshold unmet: no verified public_reaction claim")

        if any(
            claim.category == "sentiment_percentage" and claim.status == "insufficient"
            for claim in claims
        ):
            quality_warnings.append(
                "sentiment percentage requires 50 deduplicated samples across 2 platforms"
            )

        if not verified:
            return "insufficient", quality_warnings
        if len(verified) <= 2 or len(quality_warnings) > len(warnings):
            return "limited", quality_warnings

        categories = {claim.category for claim in verified}
        if len(verified) >= 3 and len(categories) >= 2:
            return "sufficient", quality_warnings
        return "limited", quality_warnings
