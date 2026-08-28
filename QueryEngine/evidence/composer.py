from __future__ import annotations

from collections import defaultdict

from .models import Claim, EvidenceRecord


SECTION_BY_CATEGORY = {
    "fact": "事实核验",
    "other": "其他已验证事实",
    "official_fact": "官方事实",
    "feature": "功能与配置",
    "features": "功能与配置",
    "limitation": "不足与限制",
    "limitations": "不足与限制",
    "pricing": "价格信息",
    "market_performance": "市场表现",
    "trend": "趋势",
    "public_feedback": "大众反馈",
    "release_fact": "发行信息",
    "tracklist": "曲目内容",
    "credits": "制作信息",
    "content_analysis": "内容分析",
    "media_interpretation": "媒体观察",
    "public_reaction": "大众反应",
    "sentiment_percentage": "样本情感分布",
}


class ReportComposer:
    def compose(
        self,
        query: str,
        claims: list[Claim],
        evidence: list[EvidenceRecord],
        quality_status: str,
        warnings: list[str],
        sections: list[dict[str, str]] | None = None,
    ) -> str:
        verified_claims = [claim for claim in claims if claim.status == "verified"]
        if not verified_claims:
            return self._compose_insufficient_report(
                query, evidence, quality_status, warnings, sections or []
            )

        lines = [
            f"# 证据报告：{query}",
            "",
            f"质量状态：{quality_status}",
        ]
        if warnings:
            lines.extend(["", "## 证据限制"])
            lines.extend(f"- 证据限制：{warning}" for warning in warnings)

        grouped: dict[str, list[Claim]] = defaultdict(list)
        for claim in verified_claims:
            grouped[claim.category].append(claim)

        rendered_ids: set[str] = set()
        for section in sections or []:
            section_claims = [
                claim
                for claim in verified_claims
                if (claim.metadata or {}).get("section_id") == section.get("section_id")
            ]
            lines.extend(["", f"## {section.get('title') or '未命名章节'}"])
            if not section_claims:
                lines.append("证据不足，未生成结论。")
                continue
            for claim in section_claims:
                lines.append(f"- {claim.statement} [{claim.claim_id}]")
                rendered_ids.add(claim.claim_id)

        for category, section_title in SECTION_BY_CATEGORY.items():
            category_claims = [
                claim for claim in grouped.get(category, []) if claim.claim_id not in rendered_ids
            ]
            if not category_claims:
                continue
            lines.extend(["", f"## {section_title}"])
            for claim in category_claims:
                lines.append(f"- {claim.statement} [{claim.claim_id}]")
                rendered_ids.add(claim.claim_id)

        known = set(SECTION_BY_CATEGORY)
        for category in sorted(set(grouped) - known):
            lines.extend(["", f"## {self._category_title(category)}"])
            for claim in grouped[category]:
                if claim.claim_id in rendered_ids:
                    continue
                lines.append(f"- {claim.statement} [{claim.claim_id}]")
                rendered_ids.add(claim.claim_id)

        lines.extend(["", "## 来源", self._source_table(evidence)])
        return "\n".join(lines)

    def _compose_insufficient_report(
        self,
        query: str,
        evidence: list[EvidenceRecord],
        quality_status: str,
        warnings: list[str],
        sections: list[dict[str, str]],
    ) -> str:
        lines = [
            "# 证据不足报告",
            "",
            f"查询：{query}",
            f"质量状态：{quality_status}",
            f"证据数量：{len(evidence)}",
            "",
            "没有 verified 状态的事实可用于生成报告，因此无法形成总体结论。",
        ]
        for section in sections:
            lines.extend(
                ["", f"## {section.get('title') or '未命名章节'}", "证据不足，未生成结论。"]
            )
        if warnings:
            lines.extend(["", "证据限制："])
            lines.extend(f"证据限制：{warning}" for warning in warnings)
        return "\n".join(lines)

    def _source_table(self, evidence: list[EvidenceRecord]) -> str:
        rows = [
            "| Evidence ID | Source Type | Platform | Title | Publication Date | Accessibility | URL |",
            "|---|---|---|---|---|---|---|",
        ]
        for item in evidence:
            rows.append(
                " | ".join(
                    [
                        "",
                        self._cell(item.evidence_id),
                        self._cell(item.source_type),
                        self._cell(item.platform),
                        self._cell(item.title),
                        self._cell(item.published_at or ""),
                        self._cell(item.accessibility),
                        self._cell(item.url),
                        "",
                    ]
                )
            )
        return "\n".join(rows)

    def _cell(self, value: object) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ").strip()

    def _category_title(self, category: str) -> str:
        value = str(category).replace("_", " ").strip()
        return value or "其他已验证事实"
