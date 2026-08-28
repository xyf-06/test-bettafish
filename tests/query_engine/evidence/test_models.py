def test_evidence_record_round_trip_preserves_job_and_provenance(evidence_factory):
    record = evidence_factory()

    restored = type(record).from_dict(record.to_dict())

    assert restored == record
    assert restored.job_id == record.job_id
    assert restored.url == record.url
    assert restored.canonical_url == record.canonical_url
    assert restored.source_type == record.source_type


def test_claim_from_proposal_forces_proposed_status_and_verification_reason():
    from QueryEngine.evidence.models import Claim

    claim = Claim.from_proposal(
        "job_123",
        7,
        {
            "category": "analysis",
            "statement": "  A proposed statement. ",
            "evidence_ids": ["ev_0001", 2],
            "confidence": 1.4,
            "status": "accepted",
            "reason": "caller supplied reason",
        },
    )

    assert claim.claim_id == "cl_0007"
    assert claim.job_id == "job_123"
    assert claim.statement == "A proposed statement."
    assert claim.evidence_ids == ["ev_0001", "2"]
    assert claim.confidence == 1.0
    assert claim.status == "proposed"
    assert claim.reason == "awaiting deterministic verification"


def test_claim_round_trip(claim_factory):
    claim = claim_factory()

    assert type(claim).from_dict(claim.to_dict()) == claim

