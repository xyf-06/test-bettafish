from QueryEngine.evidence.contract import QueryContract


def test_contract_keeps_subject_and_requested_dimensions():
    contract = QueryContract.from_query("分析小米汽车的功能以及不足，大众对他的反馈情况")

    assert contract.topic == "小米汽车"
    assert "小米汽车" in contract.topic_aliases
    assert contract.analysis_dimensions == (
        "features",
        "limitations",
        "public_feedback",
    )


def test_contract_round_trip_is_stable():
    contract = QueryContract.from_query("分析 Acme 的功能和反馈")

    assert QueryContract.from_payload(contract.to_payload()) == contract


def test_quoted_task_sentence_extracts_subject_instead_of_whole_instruction():
    contract = QueryContract.from_query(
        "分析一下“小米汽车的功能以及不足，大众对他的反馈情况”"
    )

    assert contract.topic == "小米汽车"
