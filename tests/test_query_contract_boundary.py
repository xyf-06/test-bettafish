import dataclasses
import json

import pytest

from InsightEngine.utils import query_contract


QueryContract = query_contract.QueryContract


def _full_contract() -> QueryContract:
    return QueryContract.from_components(
        original_query="研究主题仅限 Acme汽车，覆盖 Acme SUV。",
        topic="Acme汽车",
        topic_aliases=("Acme SUV",),
        facets=("反馈",),
        platforms=("zhihu",),
        date_range={"start": "2025-01-01", "end": "2025-12-31"},
    )


def test_full_payload_is_json_safe_and_contains_every_contract_field():
    contract = _full_contract()

    payload = contract.to_payload()

    assert payload == {
        "contract_id": contract.contract_id,
        "contract_version": contract.contract_version,
        "original_query": "研究主题仅限 Acme汽车，覆盖 Acme SUV。",
        "topic": "Acme汽车",
        "topic_aliases": ["Acme SUV"],
        "facets": ["反馈"],
        "platforms": ["zhihu"],
        "date_range": {"end": "2025-12-31", "start": "2025-01-01"},
    }
    assert json.loads(json.dumps(payload, ensure_ascii=False)) == payload


def test_full_payload_round_trips_and_validates_contract_identity():
    contract = _full_contract()

    restored = QueryContract.from_payload(contract.to_payload())

    assert restored == contract

    mismatched = contract.to_payload()
    mismatched["contract_id"] = "0" * 64
    with pytest.raises(ValueError, match="contract_id mismatch"):
        QueryContract.from_payload(mismatched)


def test_filter_payload_contains_only_json_safe_filter_fields():
    contract = _full_contract()

    assert contract.to_filter_payload() == {
        "contract_id": contract.contract_id,
        "contract_version": contract.contract_version,
        "original_query": "研究主题仅限 Acme汽车，覆盖 Acme SUV。",
        "topic": "Acme汽车",
        "topic_aliases": ["Acme SUV"],
        "facets": ["反馈"],
    }


@pytest.mark.parametrize(
    ("query", "expected_topic", "expected_aliases"),
    [
        (
            "研究主题仅限 Acme汽车，覆盖 Acme SUV、Acme轿车。只分析公开反馈。",
            "Acme汽车",
            ("Acme SUV", "Acme轿车"),
        ),
        (
            '研究主题仅限“星河汽车”，覆盖 "Galaxy SUV"。',
            "星河汽车",
            ("Galaxy SUV",),
        ),
    ],
)
def test_explicit_topic_boundary_is_generic_and_extracts_coverage_aliases(
    query, expected_topic, expected_aliases
):
    contract = QueryContract.from_query(query)

    assert contract.topic == expected_topic
    assert all(alias in contract.topic_aliases for alias in expected_aliases)


@pytest.mark.parametrize(
    ("query", "expected_aliases"),
    [
        ("研究主题仅限 Acme汽车 只分析公开反馈", ()),
        ("研究主题仅限 Acme汽车 重点关注公开反馈", ()),
        ("研究主题仅限 Acme汽车 覆盖 Acme SUV、Acme轿车", ("Acme SUV", "Acme轿车")),
        ("研究主题仅限 Acme汽车 时间范围 2025年", ()),
        ("研究主题仅限 Acme汽车 报告要求 提供摘要", ()),
        ("研究主题仅限Acme汽车只分析公开反馈", ()),
        ("研究主题仅限Acme汽车覆盖Acme SUV", ("Acme SUV",)),
    ],
)
def test_unpunctuated_explicit_boundary_stops_before_instruction_clauses(
    query, expected_aliases
):
    contract = QueryContract.from_query(query)

    assert contract.topic == "Acme汽车"
    assert all(alias in contract.topic_aliases for alias in expected_aliases)


@pytest.mark.parametrize(
    ("query", "expected_topic"),
    [
        ("研究协和医院新闻", "协和医院"),
        ("研究埃及航空", "埃及航空"),
    ],
)
def test_entity_internal_conjunction_characters_are_not_alias_separators(
    query, expected_topic
):
    contract = QueryContract.from_query(query)

    assert contract.topic == expected_topic
    assert contract.topic_aliases == ()


def test_explicit_coverage_splits_punctuation_and_spaced_conjunctions_only():
    contract = QueryContract.from_query(
        "研究主题仅限 航空安全，覆盖 埃及航空、协和医院、Alpha 和 Beta。"
    )

    assert contract.topic_aliases == ("埃及航空", "协和医院", "Alpha", "Beta")


def test_explicit_coverage_splits_unspaced_clear_brand_list_without_entity_fragmentation():
    contract = QueryContract.from_query("研究主题仅限航空安全覆盖小米和华为")

    assert contract.topic_aliases == ("小米", "华为")


@pytest.mark.parametrize(
    "query",
    [
        "研究主题仅限 Acme汽车，覆盖 Acme SUV，时间范围2025年",
        "研究主题仅限Acme汽车覆盖Acme SUV时间范围2025年",
        "研究主题仅限 Acme汽车，覆盖 Acme SUV，报告要求输出摘要",
    ],
)
def test_coverage_stops_at_following_instruction_boundaries(query):
    contract = QueryContract.from_query(query)

    assert contract.topic == "Acme汽车"
    assert contract.topic_aliases == ("Acme SUV",)


@pytest.mark.parametrize(
    ("query", "expected_aliases"),
    [
        ("主题仅限汽车，覆盖小米，华为，OPPO", ("小米", "华为", "OPPO")),
        ("主题仅限汽车,覆盖小米,华为,OPPO", ("小米", "华为", "OPPO")),
        ("主题仅限汽车，覆盖小米和华为和OPPO", ("小米", "华为", "OPPO")),
    ],
)
def test_coverage_keeps_multi_item_lists_until_an_instruction_boundary(
    query, expected_aliases
):
    assert QueryContract.from_query(query).topic_aliases == expected_aliases


@pytest.mark.parametrize(
    ("query", "expected_topic"),
    [
        ("ResearchGate reviews", "ResearchGate"),
        ("研究中国价格网", "中国价格网"),
        ("研究中国价格", "中国价格"),
        ("研究Acme价格", "Acme价格"),
        ("研究中国价格评价情况", "中国价格"),
    ],
)
def test_command_prefixes_and_facet_words_do_not_truncate_entity_names(
    query, expected_topic
):
    assert QueryContract.from_query(query).topic == expected_topic


def test_chinese_command_prefixes_have_a_boundary():
    assert QueryContract.from_query("研究院新闻").topic == "研究院"
    assert QueryContract.from_query("研究 Acme").topic == "Acme"
    assert QueryContract.from_query("分析苹果手机").topic == "苹果手机"
    assert QueryContract.from_query("搜索引擎新闻").topic == "搜索引擎"
    assert QueryContract.from_query("分析仪新闻").topic == "分析仪"
    assert QueryContract.from_query("研究生教育新闻").topic == "研究生教育"
    assert QueryContract.from_query("分析软件新闻").topic == "分析软件"
    assert QueryContract.from_query("搜索框新闻").topic == "搜索框"


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("topic", None),
        ("topic", "   "),
        ("topic", 7),
        ("original_query", 7),
        ("topic_aliases", "Acme SUV"),
        ("topic_aliases", b"Acme SUV"),
        ("topic_aliases", {"Acme SUV": "ignored"}),
        ("topic_aliases", ["Acme SUV", 7]),
        ("facets", "反馈"),
        ("facets", {"反馈": "ignored"}),
        ("platforms", [7]),
        ("platforms", {"zhihu": "ignored"}),
        ("contract_version", True),
        ("contract_version", 1.9),
        ("contract_version", "1"),
        ("date_range", [("start", "2025-01-01")]),
    ],
)
def test_from_components_rejects_invalid_constructor_field_types(
    field, invalid_value
):
    kwargs = {
        "original_query": "研究说明",
        "topic": "Acme汽车",
        "topic_aliases": ("Acme SUV",),
        "facets": ("反馈",),
        "platforms": ("zhihu",),
        "date_range": {"start": "2025-01-01"},
    }
    kwargs[field] = invalid_value

    with pytest.raises(ValueError, match=field):
        QueryContract.from_components(**kwargs)


def test_direct_constructor_uses_the_same_strict_collection_validation():
    with pytest.raises(ValueError, match="topic_aliases"):
        QueryContract(
            original_query="研究说明",
            topic="Acme汽车",
            topic_aliases="Acme SUV",
        )


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("topic", ""),
        ("topic", 7),
        ("original_query", 7),
        ("topic_aliases", ("Acme SUV",)),
        ("topic_aliases", ["Acme SUV", 7]),
        ("facets", "反馈"),
        ("platforms", [7]),
        ("contract_version", True),
        ("contract_version", "1"),
        ("contract_version", 2),
        ("date_range", [("start", "2025-01-01")]),
    ],
)
def test_from_payload_rejects_invalid_field_types_and_unsupported_versions(
    field, invalid_value
):
    payload = _full_contract().to_payload()
    payload[field] = invalid_value

    with pytest.raises(ValueError, match=field):
        QueryContract.from_payload(payload)


def test_nested_date_range_is_normalized_for_json_round_trip():
    contract = QueryContract.from_components(
        original_query="研究说明",
        topic="Acme汽车",
        date_range={
            "window": {"start": "2025-01-01", "inclusive": True},
            "buckets": ("daily", {"hours": (8, 20)}),
            "limit": 10,
        },
    )

    payload = contract.to_payload()
    restored = QueryContract.from_payload(
        json.loads(json.dumps(payload, ensure_ascii=False))
    )

    assert payload["date_range"]["buckets"] == ["daily", {"hours": [8, 20]}]
    assert restored == contract


def test_nested_date_range_is_immutable_and_round_trips_after_json_conversion():
    contract = QueryContract.from_components(
        original_query="研究说明",
        topic="Acme汽车",
        date_range={"window": {"start": "2025-01-01", "end": "2025-12-31"}},
    )

    with pytest.raises(TypeError):
        contract.date_range[0][1]["start"] = "changed"

    restored = QueryContract.from_payload(
        json.loads(json.dumps(contract.to_payload(), ensure_ascii=False))
    )

    assert restored == contract
    assert restored.to_payload()["date_range"]["window"]["start"] == "2025-01-01"


def test_frozen_date_range_can_be_reused_without_shape_or_identity_drift():
    original = QueryContract.from_components(
        original_query="研究说明",
        topic="Acme汽车",
        date_range={
            "window": {"start": "2025-01-01", "end": "2025-12-31"},
            "buckets": ["daily", {"hours": [8, 20]}],
        },
    )

    from_mapping = QueryContract.from_components(
        original_query=original.original_query,
        topic=original.topic,
        date_range=dict(original.date_range),
    )
    replaced = dataclasses.replace(original)

    assert from_mapping == original
    assert replaced == original
    assert from_mapping.contract_id == original.contract_id
    assert replaced.contract_id == original.contract_id
    assert from_mapping.to_payload() == original.to_payload()
    assert replaced.to_payload() == original.to_payload()


def test_date_range_tuple_of_pairs_rejects_duplicate_keys():
    with pytest.raises(ValueError, match="duplicate.*date_range|date_range.*duplicate"):
        QueryContract(
            original_query="研究说明",
            topic="Acme汽车",
            date_range=(("start", "2025-01-01"), ("start", "2025-02-01")),
        )


@pytest.mark.parametrize(
    "date_range",
    [
        {"unsupported": {"start", "end"}},
        {"window": {"start": "2025-01-01", 1: "invalid key"}},
    ],
)
def test_date_range_rejects_non_json_values(date_range):
    with pytest.raises(ValueError, match="date_range"):
        QueryContract.from_components(
            original_query="研究说明",
            topic="Acme汽车",
            date_range=date_range,
        )


def test_ambiguous_long_prompt_fails_closed_with_actionable_error():
    prompt = (
        "请研究一个对象并结合平台数据、时间范围、交付要求生成详细报告，"
        "但没有明确写出主题。"
    )

    error_type = getattr(query_contract, "QueryContractAmbiguousError", None)
    assert error_type is not None

    with pytest.raises(error_type) as exc_info:
        QueryContract.from_query(prompt)

    assert exc_info.value.code == "QUERY_CONTRACT_AMBIGUOUS"
    assert "主题仅限 XX" in str(exc_info.value)
    assert "query_contract" in str(exc_info.value)
    assert prompt[:30] not in str(exc_info.value)


@pytest.mark.parametrize(
    "query",
    [
        "请研究一个对象，例如苹果手机，并生成详细报告",
        "请研究一个对象，比如 AIGC工具，并生成详细报告",
    ],
)
def test_known_entity_mentions_in_ambiguous_prompt_do_not_resolve_topic(query):
    error_type = getattr(query_contract, "QueryContractAmbiguousError", None)
    assert error_type is not None

    with pytest.raises(error_type):
        QueryContract.from_query(query)


@pytest.mark.parametrize(
    ("query", "expected_topic"),
    [
        ("研究iphone壳评价", "iphone壳"),
        ("研究人工智能手机", "人工智能手机"),
        ("研究iphone评价", "苹果手机"),
        ("瑞幸咖啡新品反馈", "瑞幸咖啡"),
    ],
)
def test_known_entity_enrichment_requires_exact_topic_or_trigger(
    query, expected_topic
):
    assert QueryContract.from_query(query).topic == expected_topic


@pytest.mark.parametrize(
    "query",
    [
        "请研究一个对象，可以是瑞幸咖啡",
        "请研究一个对象，例如苹果手机",
        "请研究一个对象，比如 AIGC工具",
    ],
)
def test_uncertain_topic_examples_fail_closed(query):
    error_type = getattr(query_contract, "QueryContractAmbiguousError", None)
    assert error_type is not None

    with pytest.raises(error_type):
        QueryContract.from_query(query)


@pytest.mark.parametrize(
    "query",
    [
        "研究一个对象",
        "研究某个对象",
        "请分析一个主题",
        "Generate report",
    ],
)
def test_placeholder_and_report_only_queries_fail_closed(query):
    error_type = getattr(query_contract, "QueryContractAmbiguousError", None)
    assert error_type is not None

    with pytest.raises(error_type):
        QueryContract.from_query(query)


@pytest.mark.parametrize(
    ("query", "expected_topic"),
    [
        ("研究主题仅限比亚迪汽车，覆盖海豹、汉", "比亚迪汽车"),
        ("研究主题仅限华为手机，覆盖 Mate、Pura", "华为手机"),
        ("研究主题仅限某区域台风，分析公开反馈", "某区域台风"),
        ("研究主题仅限 Acme汽车，覆盖 Acme SUV", "Acme汽车"),
    ],
)
def test_unregistered_topics_resolve_without_known_entity_rule_changes(query, expected_topic):
    contract = QueryContract.from_query(query)

    assert contract.topic == expected_topic
    assert query not in contract.topic_aliases
    assert all(len(keyword) <= 30 for keyword in (contract.topic, *contract.topic_aliases))
