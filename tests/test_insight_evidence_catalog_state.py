import copy

import pytest

from InsightEngine.state import EvidenceCatalog, EvidenceCatalogError
from InsightEngine.state.state import Research, Search, State
from InsightEngine.utils.config import Settings


def catalog_with_one():
    catalog = EvidenceCatalog()
    registration = catalog.register(
        {
            "evidence_ids": ["ev-1", "ev-2"],
            "platform": "wb",
            "source_table": "weibo_note",
            "content_type": "post",
            "source_id": "post-1",
            "url": "https://example.test/post/1",
            "title": "星巴克新品",
            "content": "UBE 风味抹茶拿铁上新",
            "author": "官方",
            "published_date": "2026-08-20",
        }
    )
    return catalog, registration


def test_new_state_defaults_to_global_schema_v2():
    state = State(query="星巴克新品")

    assert state.evidence_schema_version == 3
    assert state.evidence_catalog_mode == "global"
    assert isinstance(state.evidence_catalog, EvidenceCatalog)
    assert state.evidence_catalog.entries == ()


def test_search_round_trip_preserves_catalog_and_source_identity():
    search = Search(
        query="星巴克 UBE 反馈",
        url="https://example.test/post/1",
        title="用户反馈",
        content="很好喝",
        source_keyword="星巴克八月 新品",
        platform="wb",
        source_table="weibo_note",
        content_type="post",
        source_id="post-1",
        evidence_key="a" * 64,
        citation_id="S1",
        evidence_ids=["ev-1", "ev-2"],
    )

    restored = Search.from_dict(search.to_dict())

    assert restored.source_id == "post-1"
    assert restored.evidence_key == "a" * 64
    assert restored.citation_id == "S1"
    assert restored.evidence_ids == ["ev-1", "ev-2"]


def test_research_evidence_refs_are_ordered_unique_keys():
    research = Research()

    research.add_evidence_ref("a" * 64)
    research.add_evidence_ref("b" * 64)
    research.add_evidence_ref("a" * 64)

    assert research.evidence_refs == ["a" * 64, "b" * 64]
    restored = Research.from_dict(research.to_dict())
    assert restored.evidence_refs == research.evidence_refs


def test_global_state_round_trip_preserves_catalog_and_projects_ids():
    catalog, registration = catalog_with_one()
    state = State(query="星巴克新品", evidence_catalog=catalog)
    state.add_paragraph("新品", "产品事实")
    state.paragraphs[0].research.add_evidence_ref(registration.evidence_key)

    payload = state.to_dict()
    restored = State.from_dict(payload, expected_evidence_catalog_mode="global")

    assert payload["evidence_schema_version"] == 3
    assert payload["evidence_catalog_mode"] == "global"
    assert payload["evidence_ids"] == ["ev-1", "ev-2"]
    assert restored.evidence_catalog.entries[0].citation_id == "S1"
    assert restored.evidence_ids == ["ev-1", "ev-2"]
    assert restored.paragraphs[0].research.evidence_refs == [registration.evidence_key]


def test_old_state_without_catalog_is_explicit_legacy():
    old_payload = {
        "query": "旧任务",
        "report_title": "旧报告",
        "paragraphs": [],
        "final_report": "",
        "is_completed": False,
        "created_at": "2026-08-01T00:00:00",
        "updated_at": "2026-08-01T00:00:00",
        "realtime_prefetch": {},
        "job_id": "",
        "crawl_id": "",
        "contract_id": "",
        "evidence_ids": ["legacy-ev"],
    }

    restored = State.from_dict(old_payload)

    assert restored.evidence_schema_version == 1
    assert restored.evidence_catalog_mode == "legacy"
    assert restored.evidence_ids == ["legacy-ev"]
    assert restored.evidence_catalog.entries == ()


def test_mode_mismatch_and_corrupt_global_catalog_fail_closed():
    catalog, _ = catalog_with_one()
    payload = State(query="test", evidence_catalog=catalog).to_dict()

    with pytest.raises(EvidenceCatalogError) as mismatch:
        State.from_dict(payload, expected_evidence_catalog_mode="legacy")
    assert mismatch.value.code == "EVIDENCE_CATALOG_MODE_MISMATCH"

    corrupt = copy.deepcopy(payload)
    corrupt["evidence_catalog"]["entries"][0]["citation_id"] = "S9"
    with pytest.raises(EvidenceCatalogError) as broken:
        State.from_dict(corrupt)
    assert broken.value.code == "EVIDENCE_CATALOG_CORRUPT"


def test_global_state_rejects_second_evidence_id_truth_source():
    catalog, _ = catalog_with_one()

    with pytest.raises(EvidenceCatalogError) as exc_info:
        State(query="test", evidence_catalog=catalog, evidence_ids=["different"])
    assert exc_info.value.code == "EVIDENCE_CATALOG_CORRUPT"


def test_config_defaults_global_and_rejects_unknown_mode():
    assert Settings(INSIGHT_ENGINE_API_KEY="x").INSIGHT_EVIDENCE_CATALOG_MODE == "global"
    with pytest.raises(Exception):
        Settings(INSIGHT_ENGINE_API_KEY="x", INSIGHT_EVIDENCE_CATALOG_MODE="other")

