from __future__ import annotations

import re
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

from .models import Claim, EvidenceRecord


class ClaimVerifier:
    VALID_SENTIMENT_LABELS = {"positive", "neutral", "negative"}

    def __init__(self, job_id: str, topic_anchors: list[str] | None = None, query: str | None = None):
        self.job_id = job_id
        self.topic_anchors = (
            self._dedupe_anchors(topic_anchors)
            if topic_anchors is not None
            else self.derive_topic_anchors(query or "")
        )

    def verify_all(self, claims: list[Claim], evidence: list[EvidenceRecord]) -> list[Claim]:
        return [self.verify_one(claim, evidence) for claim in claims]

    def verify_one(self, claim: Claim, evidence: list[EvidenceRecord]) -> Claim:
        if claim.job_id != self.job_id:
            return replace(claim, status="rejected", reason="claim belongs to another job")

        by_id = {item.evidence_id: item for item in evidence}
        selected = [by_id[item] for item in claim.evidence_ids if item in by_id]
        if len(selected) != len(claim.evidence_ids) or not selected:
            return replace(claim, status="rejected", reason="one or more evidence IDs are missing")
        if any(item.job_id != self.job_id for item in selected):
            return replace(claim, status="rejected", reason="evidence belongs to another job")
        if any(item.accessibility == "unavailable" for item in selected):
            return replace(claim, status="rejected", reason="unavailable evidence cannot support a claim")

        source_blob = "\n".join(f"{item.title}\n{item.content}" for item in selected)
        if self.topic_anchors and not any(anchor in source_blob for anchor in self.topic_anchors):
            return replace(claim, status="rejected", reason="evidence does not contain a query topic anchor")

        exact_failure = self._verify_exact_tokens(claim, by_id, selected)
        if exact_failure:
            return replace(claim, status="rejected", reason=exact_failure)

        if claim.category in {"public_reaction", "public_feedback"}:
            return self._verify_public_reaction(claim, by_id)
        if claim.category == "sentiment_percentage":
            return self._verify_sentiment_percentage(claim, by_id)
        if claim.category in {"tracklist", "credits"} and not any(
            item.source_type == "official" and item.accessibility == "full_text" for item in selected
        ):
            return replace(claim, status="insufficient", reason="tracklist and credits require full official text")
        if claim.category == "release_fact" and not self._has_release_support(selected):
            return replace(
                claim,
                status="insufficient",
                reason="release fact requires one official source or two independent media sources",
            )
        return replace(claim, status="verified", reason="all deterministic evidence rules passed")

    def _verify_exact_tokens(
        self,
        claim: Claim,
        by_id: dict[str, EvidenceRecord],
        selected: list[EvidenceRecord],
    ) -> str | None:
        metadata = claim.metadata or {}
        selected_ids = {item.evidence_id for item in selected}
        selected_blob = "\n".join(f"{item.title}\n{item.content}" for item in selected)

        for evidence_id, quote in dict(metadata.get("verbatim_quotes") or {}).items():
            quote_text = str(quote)
            evidence_key = str(evidence_id)
            record = by_id.get(evidence_key)
            if not quote_text:
                continue
            if record is None or evidence_key not in selected_ids:
                return f"verbatim quote not found in evidence {evidence_key}"
            record_blob = f"{record.title}\n{record.content}"
            if quote_text not in record_blob:
                return f"verbatim quote not found in evidence {evidence_key}"

        for entity in metadata.get("named_entities") or []:
            entity_text = str(entity)
            if entity_text and entity_text not in selected_blob:
                return f"named entity not found: {entity_text}"

        for value in metadata.get("numeric_values") or []:
            value_text = str(value)
            if value_text and value_text not in selected_blob:
                return f"numeric value not found: {value_text}"

        return None

    def _verify_public_reaction(self, claim: Claim, by_id: dict[str, EvidenceRecord]) -> Claim:
        filtered = self._filtered_public_samples(claim, by_id)
        metadata = self._sample_metadata(claim, filtered)
        if len(filtered) < 20 or len(metadata["platforms"]) < 2:
            return replace(
                claim,
                status="insufficient",
                reason="public reaction requires 20 deduplicated samples across 2 platforms",
                metadata=metadata,
            )
        return replace(
            claim,
            status="verified",
            reason="all deterministic evidence rules passed",
            metadata=metadata,
        )

    def _verify_sentiment_percentage(self, claim: Claim, by_id: dict[str, EvidenceRecord]) -> Claim:
        filtered = self._filtered_public_samples(claim, by_id)
        metadata = self._sample_metadata(claim, filtered)
        if len(filtered) < 50 or len(metadata["platforms"]) < 2:
            return replace(
                claim,
                status="insufficient",
                reason="sentiment percentage requires 50 deduplicated samples across 2 platforms",
                metadata=metadata,
            )

        raw_labels = dict((claim.metadata or {}).get("sentiment_labels") or {})
        labels: dict[str, str] = {}
        counts = {"positive": 0, "neutral": 0, "negative": 0}
        for item in filtered:
            label = str(raw_labels.get(item.evidence_id, ""))
            if label not in self.VALID_SENTIMENT_LABELS:
                return replace(
                    claim,
                    status="insufficient",
                    reason="sentiment percentage requires valid labels for filtered samples",
                    metadata=metadata,
                )
            labels[item.evidence_id] = label
            counts[label] += 1

        sample_size = len(filtered)
        percentages = {
            label: round(counts[label] * 100 / sample_size, 1)
            for label in ("positive", "neutral", "negative")
        }
        metadata = {
            **metadata,
            "sentiment_labels": labels,
            "counts": counts,
            "percentages": percentages,
        }
        statement = (
            f"在 {sample_size} 条可审计样本中，正向 {counts['positive']} 条"
            f"（{percentages['positive']:.1f}%）、中性 {counts['neutral']} 条"
            f"（{percentages['neutral']:.1f}%）、负向 {counts['negative']} 条"
            f"（{percentages['negative']:.1f}%）。"
        )
        return replace(
            claim,
            status="verified",
            reason="all deterministic evidence rules passed",
            statement=statement,
            metadata=metadata,
        )

    def _filtered_public_samples(self, claim: Claim, by_id: dict[str, EvidenceRecord]) -> list[EvidenceRecord]:
        metadata = claim.metadata or {}
        sample_ids = metadata.get("sample_ids") or claim.evidence_ids
        filtered: list[EvidenceRecord] = []
        seen_hashes: set[str] = set()
        for sample_id in sample_ids:
            item = by_id.get(str(sample_id))
            if item is None or item.job_id != self.job_id:
                continue
            if item.source_type != "public_discussion":
                continue
            if item.author_type != "natural_user" or item.audience_class != "general_public":
                continue
            if not str(item.content or "").strip():
                continue
            if self.topic_anchors and not self._record_contains_anchor(item):
                continue
            if item.content_hash in seen_hashes:
                continue
            seen_hashes.add(item.content_hash)
            filtered.append(item)
        return filtered

    def _sample_metadata(self, claim: Claim, records: list[EvidenceRecord]) -> dict[str, Any]:
        metadata = dict(claim.metadata or {})
        metadata.update({
            "sample_ids": [item.evidence_id for item in records],
            "sample_size": len(records),
            "platforms": sorted({str(item.platform).strip() for item in records if str(item.platform).strip()}),
        })
        return metadata

    def _record_contains_anchor(self, item: EvidenceRecord) -> bool:
        blob = f"{item.title}\n{item.content}"
        return any(anchor in blob for anchor in self.topic_anchors)

    def _has_release_support(self, selected: list[EvidenceRecord]) -> bool:
        if any(item.source_type == "official" for item in selected):
            return True

        media_hosts = {
            host
            for host in (self._host_from_url(item.canonical_url) for item in selected if item.source_type == "media")
            if host
        }
        return len(media_hosts) >= 2

    def _host_from_url(self, url: str) -> str:
        if not isinstance(url, str) or not url.strip():
            return ""
        try:
            host = urlsplit(url.strip()).netloc.lower()
        except ValueError:
            return ""
        if host.startswith("www."):
            host = host[4:]
        return host

    @classmethod
    def derive_topic_anchors(cls, query: str) -> list[str]:
        anchors: list[str] = []
        anchors.extend(re.findall(r"《([^》]+)》", query))
        anchors.extend(re.findall(r"[\"'“”‘’]([^\"'“”‘’]+)[\"'“”‘’]", query))
        anchors.extend(re.findall(r"([\u4e00-\u9fff]{2,8})新专辑", query))
        anchors.extend(
            anchor[:-1] if anchor.endswith("新") else anchor
            for anchor in re.findall(r"([\u4e00-\u9fff]{2,8})专辑", query)
        )
        anchors.extend(re.findall(r"(?<![\u4e00-\u9fffA-Za-z0-9])([A-Za-z0-9]{2,})(?![\u4e00-\u9fffA-Za-z0-9])", query))
        return cls._dedupe_anchors(anchors)

    @staticmethod
    def _dedupe_anchors(anchors: list[str] | None) -> list[str]:
        unique: list[str] = []
        seen: set[str] = set()
        for anchor in anchors or []:
            value = str(anchor).strip()
            if not value or value in seen:
                continue
            seen.add(value)
            unique.append(value)
        return unique
