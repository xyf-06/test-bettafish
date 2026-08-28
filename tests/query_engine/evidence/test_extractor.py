import json

from QueryEngine.evidence.extractor import ClaimExtractor
from QueryEngine.prompts.prompts import (
    SYSTEM_PROMPT_CLAIM_EXTRACTION,
    SYSTEM_PROMPT_FIRST_SUMMARY,
    SYSTEM_PROMPT_REFLECTION_SUMMARY,
    SYSTEM_PROMPT_REPORT_FORMATTING,
    SYSTEM_PROMPT_REPORT_STRUCTURE,
)


class FakeLLM:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def stream_invoke_to_string(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        return next(self.responses)


def evidence(evidence_factory, evidence_id="ev_1", **overrides):
    values = {
        "evidence_id": evidence_id,
        "job_id": "job_a",
        "source_type": "official",
        "platform": "qq_music",
        "url": f"https://music.example/{evidence_id}",
        "canonical_url": f"https://music.example/{evidence_id}",
        "title": "珍宝 official page",
        "content": "王赫野《珍宝》已经发行。",
        "accessibility": "full_text",
        "author_type": "official",
        "audience_class": "not_applicable",
    }
    values.update(overrides)
    return evidence_factory(**values)


def test_extractor_uses_only_returned_evidence_ids_and_forces_proposed_status(evidence_factory):
    llm = FakeLLM([json.dumps({"claims": [{
        "category": "release_fact",
        "statement": "《珍宝》已经发行。",
        "evidence_ids": ["ev_1"],
        "confidence": 0.9,
        "status": "verified",
        "reason": "model tried to self-verify",
        "metadata": {"named_entities": ["珍宝"], "numeric_values": [], "verbatim_quotes": {}},
    }]}, ensure_ascii=False)])
    extractor = ClaimExtractor(llm, "job_a")

    claims = extractor.extract("王赫野《珍宝》", [evidence(evidence_factory, "ev_1")])

    assert len(claims) == 1
    assert claims[0].status == "proposed"
    assert claims[0].reason == "awaiting deterministic verification"
    assert claims[0].evidence_ids == ["ev_1"]
    assert llm.calls[0][0] == SYSTEM_PROMPT_CLAIM_EXTRACTION
    assert json.loads(llm.calls[0][1])["topic_anchors"] == ["珍宝"]


def test_extractor_skips_unknown_and_cross_job_evidence_ids(evidence_factory):
    llm = FakeLLM([json.dumps({"claims": [
        {"category": "release_fact", "statement": "valid", "evidence_ids": ["ev_1"], "confidence": 0.8},
        {"category": "release_fact", "statement": "missing", "evidence_ids": ["ev_missing"], "confidence": 0.8},
        {"category": "release_fact", "statement": "cross", "evidence_ids": ["ev_cross"], "confidence": 0.8},
    ]})])
    extractor = ClaimExtractor(llm, "job_a")

    claims = extractor.extract(
        "王赫野《珍宝》",
        [
            evidence(evidence_factory, "ev_1"),
            evidence(evidence_factory, "ev_cross", job_id="job_b"),
        ],
    )

    payload = json.loads(llm.calls[0][1])
    assert [claim.statement for claim in claims] == ["valid"]
    assert {item["evidence_id"] for item in payload["evidence"]} == {"ev_1"}


def test_extractor_retries_invalid_json_once_then_returns_empty(evidence_factory):
    extractor = ClaimExtractor(FakeLLM(["not json", "still not json"]), "job_a")

    claims = extractor.extract("query", [evidence(evidence_factory, "ev_1")])

    assert claims == []
    assert extractor.warnings == ["claim extraction returned invalid JSON twice"]


def test_extractor_accepts_reasoning_prefix_and_json_fences(evidence_factory):
    response = """thinking before JSON
```json
{"claims": [{"category": "release_fact", "statement": "ok", "evidence_ids": ["ev_1"], "confidence": 0.6}]}
```"""
    extractor = ClaimExtractor(FakeLLM([response]), "job_a")

    claims = extractor.extract("王赫野《珍宝》", [evidence(evidence_factory, "ev_1")])

    assert [claim.statement for claim in claims] == ["ok"]


def test_claim_extraction_prompt_forbids_unlinked_or_self_verified_claims():
    assert "claims" in SYSTEM_PROMPT_CLAIM_EXTRACTION
    assert "evidence_ids" in SYSTEM_PROMPT_CLAIM_EXTRACTION
    assert "exact quote" in SYSTEM_PROMPT_CLAIM_EXTRACTION
    assert "named_entities" in SYSTEM_PROMPT_CLAIM_EXTRACTION
    assert "numeric_values" in SYSTEM_PROMPT_CLAIM_EXTRACTION
    assert "status is ignored" in SYSTEM_PROMPT_CLAIM_EXTRACTION
    assert "must never calculate percentages" in SYSTEM_PROMPT_CLAIM_EXTRACTION


def test_report_structure_prompt_is_bounded_and_non_fabricating():
    assert "report_title" in SYSTEM_PROMPT_REPORT_STRUCTURE
    assert "paragraphs" in SYSTEM_PROMPT_REPORT_STRUCTURE
    assert "at most five" in SYSTEM_PROMPT_REPORT_STRUCTURE
    assert "Do not include dates, numbers, quotations, release status, sentiment conclusions, or named organizations" in SYSTEM_PROMPT_REPORT_STRUCTURE
    assert "800-1200" not in SYSTEM_PROMPT_REPORT_STRUCTURE


def test_legacy_prompts_remove_fabrication_pressure():
    combined = "\n".join([
        SYSTEM_PROMPT_FIRST_SUMMARY,
        SYSTEM_PROMPT_REFLECTION_SUMMARY,
        SYSTEM_PROMPT_REPORT_FORMATTING,
    ])

    assert "800-1200" not in combined
    assert "10,000" not in combined
    assert "一万" not in combined
    assert "每100字" not in combined
    assert "信息密度" not in combined
    assert "大量使用" not in combined
    assert "专业图表" not in combined
    assert "explicit source IDs" in combined
    assert "explicit unknowns" in combined
    assert "Do not add claims during formatting" in SYSTEM_PROMPT_REPORT_FORMATTING

