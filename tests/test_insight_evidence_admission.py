import pytest

from InsightEngine.utils.evidence_admission import (
    EvidenceAdmissionPolicy,
    extract_explicit_markets,
)
from InsightEngine.utils.query_contract import QueryContract


def contract(query="分析星巴克八月新品内容以及大众反馈情况"):
    return QueryContract.from_components(
        original_query=query,
        topic="星巴克",
        topic_aliases=("Starbucks",),
        facets=("新品", "反馈"),
    )


def iphone_feedback_contract():
    return QueryContract.from_components(
        original_query="分析iPhone17的大众反馈情况",
        topic="iPhone17",
        topic_aliases=(
            "iPhone 17",
            "iPhone-17",
            "苹果iPhone17",
            "苹果 iPhone 17",
        ),
        facets=("反馈",),
    )


def evidence(title, content, **extra):
    payload = {
        "title": title,
        "content": content,
        "url": "https://example.test/item",
        "platform": "wb",
        "source_table": "weibo_note",
        "content_type": "post",
        "published_date": "2026-08-20",
    }
    payload.update(extra)
    return payload


def test_brand_only_bgm_and_reading_location_are_rejected():
    policy = EvidenceAdmissionPolicy(contract())

    bgm = policy.evaluate(
        evidence("星巴克BGM音乐收藏", "适合放松、学习和睡眠的爵士音乐。")
    )
    reading = policy.evaluate(
        evidence("八月读书笔记", "天气很热，于是钻进星巴克里看书。")
    )

    assert bgm.accepted is False
    assert reading.accepted is False
    assert "FACET_MISSING" in bgm.reason_codes
    assert "FACET_MISSING" in reading.reason_codes


def test_employee_or_tag_only_records_are_rejected_as_too_weak():
    policy = EvidenceAdmissionPolicy(contract())

    employee = policy.evaluate(
        evidence("星巴克伙伴", "今天分享门店员工排班日常。")
    )
    tag_only = policy.evaluate(
        evidence("#星巴克 #星巴克新品", "#员工 #门店", content_type="video")
    )

    assert employee.accepted is False
    assert "FACET_MISSING" in employee.reason_codes
    assert tag_only.accepted is False
    assert "CONTENT_TOO_WEAK" in tag_only.reason_codes


def test_official_product_fact_and_actual_feedback_are_accepted_for_different_facets():
    policy = EvidenceAdmissionPolicy(contract())

    official = policy.evaluate(
        evidence(
            "星巴克中国八月新品公告",
            "UBE风味抹茶拿铁于8月20日在中国大陆门店上市。",
            platform="official",
            source_table="starbucks_cn_news",
            content_type="official_announcement",
            url="https://www.starbucks.com.cn/about/news/ube",
        )
    )
    feedback = policy.evaluate(
        evidence(
            "星巴克UBE新品试喝",
            "UBE风味抹茶拿铁紫薯香明显，我觉得偏甜但很好喝。",
            content_type="comment",
        )
    )

    assert official.accepted is True
    assert "新品" in official.matched_facets
    assert feedback.accepted is True
    assert "反馈" in feedback.matched_facets


def test_source_keyword_cannot_make_unrelated_body_relevant():
    policy = EvidenceAdmissionPolicy(contract())
    result = policy.evaluate(
        evidence(
            "爵士乐收藏",
            "适合学习的背景音乐。",
            source_keyword="星巴克八月 新品 反馈",
        )
    )
    assert result.accepted is False
    assert "SUBJECT_MISSING" in result.reason_codes


def test_verified_parent_allows_substantive_comment_to_inherit_subject_and_feedback():
    result = EvidenceAdmissionPolicy(iphone_feedback_contract()).evaluate(
        evidence(
            "",
            "信号差",
            content_type="comment",
            source_id="comment-1",
            source_table="weibo_note_comment",
            parent_source_id="post-1",
            parent_source_table="weibo_note",
            parent_subject_verified=True,
            source_keyword="iPhone17",
        )
    )

    assert result.accepted is True
    assert result.reason_codes == ()
    assert "反馈" in result.matched_facets


@pytest.mark.parametrize(
    "overrides",
    [
        {"parent_subject_verified": False},
        {"parent_source_id": ""},
        {"parent_source_table": ""},
        {"source_id": ""},
    ],
)
def test_comment_without_complete_verified_parent_binding_cannot_inherit(overrides):
    payload = evidence(
        "",
        "信号差",
        content_type="comment",
        source_id="comment-1",
        source_table="weibo_note_comment",
        parent_source_id="post-1",
        parent_source_table="weibo_note",
        parent_subject_verified=True,
        source_keyword="iPhone17",
    )
    payload.update(overrides)

    result = EvidenceAdmissionPolicy(iphone_feedback_contract()).evaluate(payload)

    assert result.accepted is False
    assert "SUBJECT_MISSING" in result.reason_codes


def test_verified_parent_does_not_rescue_empty_or_advertising_comment():
    policy = EvidenceAdmissionPolicy(iphone_feedback_contract())
    empty = policy.evaluate(
        evidence(
            "",
            "好",
            content_type="comment",
            source_id="comment-1",
            parent_source_id="post-1",
            parent_source_table="weibo_note",
            parent_subject_verified=True,
        )
    )
    advertisement = policy.evaluate(
        evidence(
            "",
            "加微信购买",
            content_type="comment",
            source_id="comment-2",
            parent_source_id="post-1",
            parent_source_table="weibo_note",
            parent_subject_verified=True,
        )
    )

    assert "CONTENT_TOO_WEAK" in empty.reason_codes
    assert "CONTENT_TOO_WEAK" in advertisement.reason_codes


def test_parent_post_still_requires_body_subject_not_source_keyword():
    result = EvidenceAdmissionPolicy(iphone_feedback_contract()).evaluate(
        evidence(
            "爵士乐收藏",
            "适合学习的背景音乐",
            source_keyword="iPhone17",
            parent_subject_verified=True,
        )
    )

    assert result.accepted is False
    assert "SUBJECT_MISSING" in result.reason_codes


def test_explicit_mainland_scope_rejects_taiwan_but_unspecified_scope_does_not():
    mainland_policy = EvidenceAdmissionPolicy(
        contract("分析中国大陆星巴克八月新品内容以及大众反馈情况")
    )
    taiwan = evidence(
        "台湾星巴克八月新品",
        "中国台湾门店推出麝香葡萄星冰乐。",
        url="https://www.starbucks.com.tw/menu",
    )

    rejected = mainland_policy.evaluate(taiwan)
    global_result = EvidenceAdmissionPolicy(contract()).evaluate(taiwan)

    assert extract_explicit_markets(contract().original_query) == ()
    assert extract_explicit_markets(mainland_policy.contract.original_query) == (
        "cn_mainland",
    )
    assert rejected.accepted is False
    assert "MARKET_MISMATCH" in rejected.reason_codes
    assert global_result.accepted is True


def test_explicit_date_range_rejects_out_of_range_evidence():
    dated = QueryContract.from_components(
        original_query="分析星巴克新品反馈",
        topic="星巴克",
        facets=("新品", "反馈"),
        date_range={"start_date": "2026-08-01", "end_date": "2026-08-31"},
    )
    result = EvidenceAdmissionPolicy(dated).evaluate(
        evidence("星巴克新品", "新品拿铁上市。", published_date="2026-07-20")
    )
    assert result.accepted is False
    assert "DATE_OUT_OF_RANGE" in result.reason_codes
