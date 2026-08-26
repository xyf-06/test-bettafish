import pytest

from InsightEngine.utils.query_contract import (
    QueryContract,
    QueryContractAmbiguousError,
)
from InsightEngine.utils.query_planner import build_anchored_query_plan


def test_query_contract_extracts_luckin_brand_topic_aliases_and_facets():
    prompt = (
        "按照这个流程，用Insight engine让他能自主调用一次mindspider这个爬虫模块，"
        "再从数据库中分析各平台数据，在这个功能下分析“瑞幸咖啡新品内容以及大众反馈情况”。"
        "报告要求：所有数字、趋势、结论和情感判断必须绑定 search_history 原始证据。"
    )

    contract = QueryContract.from_query(prompt)

    assert contract.topic == "瑞幸咖啡"
    assert "瑞幸" in contract.topic_aliases
    assert "luckin" in contract.topic_aliases
    assert "新品" in contract.facets
    assert "反馈" in contract.facets
    assert contract.topic != "瑞幸咖啡新品内容以及大众反馈情况"


def test_query_contract_extracts_generic_brand_and_facets_without_known_rule():
    contract = QueryContract.from_query("分析“库迪咖啡新品反馈和价格评价情况”")

    assert contract.topic == "库迪咖啡"
    assert contract.topic_aliases == ()
    assert "新品" in contract.facets
    assert "反馈" in contract.facets
    assert "价格" in contract.facets
    assert "评价" in contract.facets


def test_query_planner_uses_topic_aliases_and_facets_without_full_prompt():
    prompt = "按照这个流程，在这个功能下分析“瑞幸咖啡新品内容以及大众反馈情况”"
    contract = QueryContract.from_query(prompt)

    planned = build_anchored_query_plan(
        prompt,
        contract.topic,
        optimized_keywords=("大众反馈", "价格评价"),
        topic_aliases=contract.topic_aliases,
        facets=contract.facets,
        max_queries=12,
    )

    joined = "\n".join(planned)
    assert "瑞幸咖啡新品内容以及大众反馈情况" not in joined
    assert "瑞幸咖啡" in planned
    assert "瑞幸" in planned
    assert any(query in planned for query in ("luckin", "Luckin Coffee"))
    assert "瑞幸咖啡 新品" in planned
    assert "瑞幸咖啡 评价" in planned
    assert all(
        ("瑞幸咖啡" in query or "瑞幸" in query or "luckin" in query.lower())
        for query in planned
    )


@pytest.mark.parametrize(
    ("query", "expected_topic", "expected_facet"),
    [
        ("分析iPhone17大众反馈情况", "iPhone17", "反馈"),
        ("分析iPhone17的大众反馈情况", "iPhone17", "反馈"),
        ("分析iPhone17用户评价", "iPhone17", "评价"),
        ("分析iPhone17的消费者口碑", "iPhone17", "口碑"),
        ("分析大众汽车用户反馈", "大众汽车", "反馈"),
    ],
)
def test_feedback_audience_suffix_is_removed_as_one_intent(
    query, expected_topic, expected_facet
):
    contract = QueryContract.from_query(query)

    assert contract.topic == expected_topic
    assert expected_facet in contract.facets


def test_feedback_audience_without_a_subject_fails_closed():
    with pytest.raises(QueryContractAmbiguousError):
        QueryContract.from_query("分析大众反馈情况")


def test_iphone_numeric_model_aliases_are_exact_and_narrow():
    contract = QueryContract.from_query("分析iPhone17的大众反馈情况")

    assert contract.topic == "iPhone17"
    assert contract.topic_aliases == (
        "iPhone 17",
        "iPhone-17",
        "苹果iPhone17",
        "苹果 iPhone 17",
    )
    forbidden = {"iPhone", "苹果手机", "iPhone16", "iPhone18", "iPhone17 Pro"}
    assert forbidden.isdisjoint(contract.topic_aliases)
