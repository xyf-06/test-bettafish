from types import SimpleNamespace
import inspect
import json
import sys
from unittest.mock import patch

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.utils.query_contract import QueryContract
from mcp_server import bettafish_async_jobs
from mcp_server.error_codes import InvalidCrawlRequest, StructuredCrawlError


def _contract():
    return QueryContract.from_components(
        original_query="研究主题仅限 Acme汽车，覆盖 Acme SUV。",
        topic="Acme汽车",
        topic_aliases=("Acme SUV",),
        facets=("反馈",),
        platforms=("zhihu",),
        date_range={"start": "2025-01-01", "end": "2025-12-31"},
    )


def test_research_initialization_uses_supplied_contract_without_reparsing_query():
    agent = object.__new__(DeepSearchAgent)
    agent.query_contract = None
    agent.state = SimpleNamespace()
    contract = _contract()

    with patch(
        "InsightEngine.agent.QueryContract.from_query",
        side_effect=AssertionError("supplied contracts must not be reparsed"),
    ):
        agent._initialize_research_contract(contract.original_query, contract)

    assert agent.query_contract is contract
    assert agent.state.query == contract.original_query


def test_research_initialization_rejects_query_that_conflicts_with_contract():
    agent = object.__new__(DeepSearchAgent)
    contract = _contract()

    with pytest.raises(ValueError, match="must match query_contract.original_query"):
        agent._initialize_research_contract("研究主题仅限 Other汽车", contract)


def test_research_initialization_parses_legacy_text_only_when_contract_is_absent():
    agent = object.__new__(DeepSearchAgent)
    agent.query_contract = None
    agent.state = SimpleNamespace()

    agent._initialize_research_contract("研究主题仅限 Acme汽车，覆盖 Acme SUV。", None)

    assert agent.query_contract.topic == "Acme汽车"
    assert agent.state.query == agent.query_contract.original_query


def test_engine_script_reconstructs_json_contract_before_insight_research():
    contract = _contract()

    script = bettafish_async_jobs._build_engine_script(
        "InsightEngine.agent",
        contract.original_query,
        True,
        "insight",
        query_contract_payload=contract.to_payload(),
    )

    compile(script, "<generated-insight-worker>", "exec")
    assert "QueryContract.from_payload" in script
    assert "query_contract=query_contract" in script


def test_engine_contract_payload_round_trips_through_job_helpers():
    contract = _contract()

    payload = bettafish_async_jobs._query_contract_payload(contract)
    restored = bettafish_async_jobs._query_contract_from_payload(payload)

    assert restored == contract
    assert payload == contract.to_payload()


def test_engine_contract_uses_query_when_original_query_is_omitted():
    contract = _contract()
    payload = contract.to_payload()
    payload.pop("original_query")

    restored = bettafish_async_jobs._validate_engine_contract(
        "insight", contract.original_query, payload
    )

    assert restored.original_query == contract.original_query


def test_engine_contract_rejects_conflicting_original_query():
    contract = _contract()
    payload = contract.to_payload()
    payload["original_query"] = "研究主题仅限 Other汽车"

    with pytest.raises(InvalidCrawlRequest, match="must match query"):
        bettafish_async_jobs._validate_engine_contract(
            "insight", contract.original_query, payload
        )


def test_query_engine_rejects_structured_contract_before_worker_creation():
    with pytest.raises(ValueError, match="only supported for the insight engine"):
        bettafish_async_jobs._validate_engine_contract(
            "query", "analyze Acme", _contract().to_payload()
        )


def test_research_keeps_legacy_second_positional_save_report_argument():
    parameter = inspect.signature(DeepSearchAgent.research).parameters["save_report"]

    assert parameter.kind is not inspect.Parameter.KEYWORD_ONLY


def test_start_engine_job_persists_json_safe_contract_payload(tmp_path):
    contract = _contract()

    class FakeProc:
        pid = 4321

    with patch(
        "mcp_server.bettafish_async_jobs.subprocess.Popen",
        return_value=FakeProc(),
    ):
        result = bettafish_async_jobs.start_engine_job(
            project_root=tmp_path,
            report_dirs=[],
            engine_command=[sys.executable],
            engine="insight",
            query=contract.original_query,
            query_contract_payload=contract.to_payload(),
        )

    job_payload = json.loads(
        (tmp_path / ".mcp_jobs" / f"{result['job_id']}.json").read_text(encoding="utf-8")
    )
    restored = QueryContract.from_payload(job_payload["query_contract"])
    assert restored.contract_id == contract.contract_id
    assert restored.topic == contract.topic
    assert restored.topic_aliases == contract.topic_aliases
    assert restored.facets == contract.facets
    assert job_payload["contract_source"] == "explicit"


def test_start_engine_job_marks_valid_legacy_text_source(tmp_path):
    class FakeProc:
        pid = 4322

    with patch(
        "mcp_server.bettafish_async_jobs.subprocess.Popen",
        return_value=FakeProc(),
    ):
        result = bettafish_async_jobs.start_engine_job(
            project_root=tmp_path,
            report_dirs=[],
            engine_command=[sys.executable],
            engine="insight",
            query="研究主题仅限 Acme汽车，覆盖 Acme SUV",
        )

    job_payload = json.loads(
        (tmp_path / ".mcp_jobs" / f"{result['job_id']}.json").read_text(encoding="utf-8")
    )
    assert job_payload["contract_source"] == "legacy_text"
    assert job_payload["query_contract"]["topic"] == "Acme汽车"


def test_ambiguous_legacy_text_is_rejected_before_worker_creation(tmp_path):
    with patch("mcp_server.bettafish_async_jobs.subprocess.Popen") as popen:
        with pytest.raises(StructuredCrawlError) as exc_info:
            bettafish_async_jobs.start_engine_job(
                project_root=tmp_path,
                report_dirs=[],
                engine_command=[sys.executable],
                engine="insight",
                query="请结合平台数据生成详细报告，但未提供研究对象",
            )

    assert exc_info.value.code == "QUERY_CONTRACT_AMBIGUOUS"
    popen.assert_not_called()
