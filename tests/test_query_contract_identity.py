import dataclasses
import re

from InsightEngine.utils.query_contract import QueryContract


def test_from_query_assigns_versioned_contract_identity():
    contract = QueryContract.from_query("analyze Acme new products and feedback")

    assert contract.contract_version == 1
    assert re.fullmatch(r"[0-9a-f]{64}", contract.contract_id)
    assert contract.contract_id == QueryContract.from_query(
        "analyze Acme new products and feedback"
    ).contract_id


def test_contract_identity_ignores_collection_order_and_duplicate_values():
    first = QueryContract.from_components(
        original_query="first instruction",
        topic="Acme",
        topic_aliases=("ACME", "Acme Inc"),
        facets=("feedback", "price"),
        platforms=("wb", "bili"),
        date_range={"mode": "recent", "days": 30},
    )
    second = QueryContract.from_components(
        original_query="different instruction",
        topic=" Acme ",
        topic_aliases=("Acme Inc", "ACME", "ACME"),
        facets=("price", "feedback"),
        platforms=("bili", "wb", "wb"),
        date_range={"days": 30, "mode": "recent"},
    )

    assert first.contract_id == second.contract_id


def test_contract_identity_changes_when_semantic_contract_changes():
    base = QueryContract.from_components(
        original_query="instruction",
        topic="Acme",
        facets=("feedback",),
        platforms=("wb",),
    )
    changed = QueryContract.from_components(
        original_query="instruction",
        topic="Acme",
        facets=("price",),
        platforms=("wb",),
    )

    assert base.contract_id != changed.contract_id


def test_contract_is_immutable():
    contract = QueryContract.from_query("analyze Acme")

    try:
        contract.topic = "Other"
    except dataclasses.FrozenInstanceError:
        pass
    else:
        raise AssertionError("QueryContract must remain immutable")
