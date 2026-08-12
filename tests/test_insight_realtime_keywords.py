from InsightEngine.utils.mindspider_prefetch import build_realtime_keywords


def test_build_realtime_keywords_uses_luckin_contract_not_full_prompt():
    prompt = (
        "按照这个流程，用Insight engine让他能自主调用一次mindspider这个爬虫模块，"
        "再从数据库中分析各平台数据，在这个功能下分析“瑞幸咖啡新品内容以及大众反馈情况”。"
    )

    keywords = build_realtime_keywords(prompt, max_keywords=10)

    joined = "\n".join(keywords)
    assert "瑞幸咖啡新品内容以及大众反馈情况" not in joined
    assert "瑞幸咖啡" in keywords
    assert "瑞幸" in keywords
    assert "luckin" in keywords
    assert "瑞幸咖啡 新品" in keywords
    assert "瑞幸咖啡 评价" in keywords


def test_build_realtime_keywords_keeps_typhoon_expansions():
    keywords = build_realtime_keywords("上海台风", max_keywords=6)

    assert keywords[:3] == ["上海台风", "上海台风 预警", "上海台风 防汛防台"]
    assert "上海台风 暴雨" in keywords
