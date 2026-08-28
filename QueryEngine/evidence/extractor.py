from __future__ import annotations

import json
from typing import Any

from QueryEngine.prompts.prompts import SYSTEM_PROMPT_CLAIM_EXTRACTION
from QueryEngine.utils.text_processing import clean_json_tags, remove_reasoning_from_output

from .models import Claim, EvidenceRecord
from .verifier import ClaimVerifier


class ClaimExtractor:
    def __init__(self, llm_client: Any, job_id: str, topic_anchors: list[str] | None = None):
        self.llm_client = llm_client
        self.job_id = job_id
        self.topic_anchors = list(topic_anchors or [])
        self.warnings: list[str] = []
        self.response_metadata: list[dict[str, Any]] = []

    def extract(self, query: str, evidence: list[EvidenceRecord]) -> list[Claim]:
        owned_evidence = [item for item in evidence if item.job_id == self.job_id]
        allowed_ids = {item.evidence_id for item in owned_evidence}
        message = json.dumps(
            {
                "job_id": self.job_id,
                "query": query,
                "topic_anchors": self.topic_anchors or ClaimVerifier.derive_topic_anchors(query),
                "evidence": [item.to_dict() for item in owned_evidence],
            },
            ensure_ascii=False,
        )
        for attempt in range(1, 3):
            raw = self.llm_client.stream_invoke_to_string(SYSTEM_PROMPT_CLAIM_EXTRACTION, message)
            metadata_getter = getattr(self.llm_client, "get_last_response_metadata", None)
            metadata = metadata_getter() if callable(metadata_getter) else {}
            if metadata:
                self.response_metadata.append(
                    {"stage": "claim_extraction", "attempt": attempt, **metadata}
                )
            try:
                payload = json.loads(clean_json_tags(remove_reasoning_from_output(raw)))
            except (json.JSONDecodeError, TypeError):
                continue
            rows = payload.get("claims", []) if isinstance(payload, dict) else []
            claims: list[Claim] = []
            for ordinal, row in enumerate(rows, 1):
                if not isinstance(row, dict):
                    continue
                proposed_ids = {str(value) for value in row.get("evidence_ids", [])}
                if not proposed_ids or not proposed_ids.issubset(allowed_ids):
                    continue
                claims.append(Claim.from_proposal(self.job_id, ordinal, row))
            return claims
        self.warnings.append("claim extraction returned invalid JSON twice")
        return []
