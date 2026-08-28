import pytest

from QueryEngine.evidence.models import Claim, EvidenceRecord


@pytest.fixture
def evidence_factory():
    def make(**overrides):
        values = {
            "evidence_id": "ev_0001",
            "job_id": "job_123",
            "source_type": "article",
            "platform": "example",
            "url": "https://example.com/story",
            "canonical_url": "https://example.com/story",
            "title": "Example story",
            "published_at": "2026-08-05T00:00:00Z",
            "collected_at": "2026-08-05T01:00:00Z",
            "content": "A sourced statement.",
            "content_hash": "sha256:abc",
            "relevance": 0.9,
            "accessibility": "public",
            "author_type": "publisher",
            "audience_class": "general",
        }
        values.update(overrides)
        return EvidenceRecord(**values)

    return make


@pytest.fixture
def claim_factory():
    def make(**overrides):
        values = {
            "claim_id": "cl_0001",
            "job_id": "job_123",
            "category": "fact",
            "statement": "A sourced claim.",
            "evidence_ids": ["ev_0001"],
            "confidence": 0.8,
            "status": "proposed",
            "reason": "awaiting deterministic verification",
        }
        values.update(overrides)
        return Claim(**values)

    return make

