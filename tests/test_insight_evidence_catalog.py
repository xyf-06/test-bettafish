import copy

import pytest

from InsightEngine.state.evidence_catalog import (
    EVIDENCE_CATALOG_SCHEMA_VERSION,
    EvidenceCatalog,
    EvidenceCatalogError,
    build_evidence_key,
)


def raw_evidence(**overrides):
    payload = {
        "evidence_id": "ev-run-1",
        "platform": "WB",
        "source_table": "weibo_note",
        "content_type": "post",
        "source_id": "post-123",
        "url": "HTTPS://Example.COM:443/post/123?utm_source=x&b=2&a=1#reply",
        "title": "  星巴克\u200b UBE 新品  ",
        "content": "UBE   风味抹茶拿铁于八月上新。",
        "author": "官方账号",
        "published_date": "2026-08-20",
    }
    payload.update(overrides)
    return payload


def test_register_allocates_and_reuses_stable_citation_id():
    catalog = EvidenceCatalog()

    first = catalog.register(raw_evidence())
    second = catalog.register(raw_evidence(evidence_id="ev-run-2"))

    assert first.evidence_key == second.evidence_key
    assert first.citation_id == second.citation_id == "S1"
    assert first.reused is False
    assert second.reused is True
    entry = catalog.entries[0]
    assert entry.evidence_ids == ("ev-run-1", "ev-run-2")
    assert entry.platform == "wb"
    assert entry.url == "https://example.com/post/123?a=1&b=2"
    assert entry.title == "星巴克 UBE 新品"


def test_source_identity_prevents_two_snapshots_from_silently_merging():
    catalog = EvidenceCatalog()
    catalog.register(raw_evidence())

    with pytest.raises(EvidenceCatalogError) as exc_info:
        catalog.register(raw_evidence(content="同一平台帖子被替换成不同正文"))

    assert exc_info.value.code == "EVIDENCE_IDENTITY_CONFLICT"
    assert len(catalog.entries) == 1


def test_permanent_id_cannot_point_to_two_different_evidence_keys():
    catalog = EvidenceCatalog()
    catalog.register(raw_evidence())

    with pytest.raises(EvidenceCatalogError) as exc_info:
        catalog.register(
            raw_evidence(
                source_id="post-999",
                url="https://example.com/post/999",
                title="另一条帖子",
                content="另一条内容",
            )
        )

    assert exc_info.value.code == "EVIDENCE_IDENTITY_CONFLICT"


def test_content_fingerprint_reuses_equivalent_url_without_source_id():
    catalog = EvidenceCatalog()
    first = raw_evidence(source_id="", evidence_id="ev-a")
    second = raw_evidence(
        source_id="",
        evidence_id="ev-b",
        url="https://example.com/post/123?a=1&b=2&utm_medium=social",
    )

    one = catalog.register(first)
    two = catalog.register(second)

    assert one.evidence_key == two.evidence_key
    assert len(catalog.entries) == 1
    assert catalog.entries[0].evidence_ids == ("ev-a", "ev-b")


def test_registration_enriches_empty_metadata_but_rejects_nonempty_difference():
    catalog = EvidenceCatalog()
    first = raw_evidence(author="", evidence_id="")
    catalog.register(first)

    reused = catalog.register(raw_evidence(author="官方账号", evidence_id="ev-later"))

    assert reused.reused is True
    assert catalog.entries[0].author == "官方账号"
    assert catalog.entries[0].evidence_ids == ("ev-later",)


@pytest.mark.parametrize(
    "payload",
    [
        raw_evidence(source_id="", url="", title="", content=""),
        raw_evidence(platform=""),
        raw_evidence(source_table=""),
        raw_evidence(content_type=""),
    ],
)
def test_unreliable_identity_is_rejected(payload):
    with pytest.raises(EvidenceCatalogError) as exc_info:
        EvidenceCatalog().register(payload)
    assert exc_info.value.code == "INVALID_EVIDENCE_IDENTITY"


def test_resolve_preserves_global_ids_and_allows_visible_gaps():
    catalog = EvidenceCatalog()
    refs = []
    for index in range(1, 5):
        registration = catalog.register(
            raw_evidence(
                evidence_id=f"ev-{index}",
                source_id=f"post-{index}",
                url=f"https://example.com/post/{index}",
                title=f"来源 {index}",
                content=f"内容 {index}",
            )
        )
        refs.append(registration.evidence_key)

    pack = catalog.resolve((refs[0], refs[2]))

    assert [source.source_id for source in pack.sources] == ["S1", "S3"]
    assert [source.title for source in pack.sources] == ["来源 1", "来源 3"]
    assert catalog.resolve((refs[2], refs[2])).sources[0].source_id == "S3"


def test_round_trip_preserves_numbering_and_next_allocation():
    catalog = EvidenceCatalog()
    catalog.register(raw_evidence())
    restored = EvidenceCatalog.from_dict(catalog.to_dict())

    second = restored.register(
        raw_evidence(
            evidence_id="ev-new",
            source_id="post-new",
            url="https://example.com/post/new",
            title="新来源",
            content="新内容",
        )
    )

    assert restored.schema_version == EVIDENCE_CATALOG_SCHEMA_VERSION
    assert restored.entries[0].citation_id == "S1"
    assert second.citation_id == "S2"


@pytest.mark.parametrize("mutation", ["duplicate_id", "bad_sequence", "bad_key", "unknown_field"])
def test_corrupt_serialized_catalog_is_rejected(mutation):
    catalog = EvidenceCatalog()
    catalog.register(raw_evidence())
    catalog.register(
        raw_evidence(
            evidence_id="ev-2",
            source_id="post-2",
            url="https://example.com/post/2",
            title="来源 2",
            content="内容 2",
        )
    )
    payload = copy.deepcopy(catalog.to_dict())
    if mutation == "duplicate_id":
        payload["entries"][1]["citation_id"] = "S1"
    elif mutation == "bad_sequence":
        payload["entries"][1]["citation_id"] = "S9"
    elif mutation == "bad_key":
        payload["entries"][0]["evidence_key"] = "0" * 64
    else:
        payload["unexpected"] = True

    with pytest.raises(EvidenceCatalogError) as exc_info:
        EvidenceCatalog.from_dict(payload)
    assert exc_info.value.code == "EVIDENCE_CATALOG_CORRUPT"


def test_build_evidence_key_is_deterministic_and_versioned():
    assert build_evidence_key(raw_evidence()) == build_evidence_key(raw_evidence())
    assert len(build_evidence_key(raw_evidence())) == 64

