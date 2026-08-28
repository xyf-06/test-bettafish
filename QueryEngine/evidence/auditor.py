from __future__ import annotations

import re

from .models import AuditIssue, AuditResult, Claim, EvidenceRecord


CLAIM_LINE = re.compile(r"^- (?P<statement>.+) \[(?P<claim_id>cl_\d{4})\]$")


class ReportAuditor:
    def audit(
        self,
        report: str,
        query: str,
        claims: list[Claim],
        evidence: list[EvidenceRecord],
    ) -> AuditResult:
        verified = {item.claim_id: item for item in claims if item.status == "verified"}
        evidence_by_id = {item.evidence_id: item for item in evidence}
        issues: list[AuditIssue] = []
        rendered_ids: set[str] = set()
        in_sources = False

        for raw_line in report.splitlines():
            line = raw_line.strip()
            if line == "## 来源":
                in_sources = True
                continue
            if in_sources or not line.startswith("-"):
                continue

            match = CLAIM_LINE.match(line)
            if not match:
                if line.startswith("- 证据限制："):
                    continue
                issues.append(AuditIssue("uncited_fact_line", f"uncited fact line: {line}"))
                continue

            claim_id = match.group("claim_id")
            rendered_ids.add(claim_id)
            claim = verified.get(claim_id)
            if claim is None:
                issues.append(
                    AuditIssue("unknown_claim_id", f"unknown verified claim: {claim_id}", claim_id)
                )
                continue

            if match.group("statement") != claim.statement:
                issues.append(
                    AuditIssue("claim_text_changed", f"report text differs from {claim_id}", claim_id)
                )

            missing = [item for item in claim.evidence_ids if item not in evidence_by_id]
            if missing:
                issues.append(
                    AuditIssue("missing_evidence", f"missing evidence for {claim_id}: {missing}", claim_id)
                )
            elif any(evidence_by_id[item].job_id != claim.job_id for item in claim.evidence_ids):
                issues.append(
                    AuditIssue("cross_job_evidence", f"cross-job evidence for {claim_id}", claim_id)
                )

        for claim_id in sorted(set(verified) - rendered_ids):
            issues.append(
                AuditIssue("missing_claim_line", f"verified claim not rendered: {claim_id}", claim_id)
            )

        return AuditResult(passed=not issues, issues=issues)

