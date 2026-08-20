from types import SimpleNamespace

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.nodes.formatting_node import ReportFormattingNode
from InsightEngine.state import State
from InsightEngine.utils.query_contract import QueryContract
from mcp_server.error_codes import StructuredCrawlError


class NoLLM:
    def chat(self, *args, **kwargs):
        raise AssertionError("structured evidence report must not call the LLM")


class NoSearchAgency:
    def __getattr__(self, name):
        raise AssertionError(f"structured evidence report must not query the database: {name}")


def _agent(tmp_path):
    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(
        OUTPUT_DIR=str(tmp_path / "reports"),
        SAVE_INTERMEDIATE_STATES=False,
    )
    agent.report_formatting_node = ReportFormattingNode(NoLLM())
    agent.search_agency = NoSearchAgency()
    agent.state = State()
    agent.query_contract = None
    agent.last_report_path = None
    return agent


def _contract():
    return QueryContract.from_components(
        original_query="Analyze Acme feedback",
        topic="Acme",
        facets=("feedback",),
        platforms=("wb",),
    )


def _evidence(contract):
    return {
        "evidence_id": "e-1",
        "crawl_id": "crawl-1",
        "contract_id": contract.contract_id,
        "platform": "wb",
        "content_type": "content",
        "source_id": "wb-1",
        "source_url": "https://example.test/wb-1",
        "source_keyword": "Acme feedback",
        "title": "Acme feedback sample",
        "content": "Acme received 12 feedback responses.",
        "relevance_score": 1.0,
        "accepted": True,
    }


def test_structured_insight_uses_only_supplied_accepted_evidence(tmp_path):
    agent = _agent(tmp_path)
    contract = _contract()

    report = agent.research_from_crawl_evidence(
        contract=contract,
        job_id="job-1",
        crawl_id="crawl-1",
        contract_id=contract.contract_id,
        evidence_records=[_evidence(contract)],
        save_report=False,
    )

    assert "Acme received 12 feedback responses.[S1]" in report
    assert "https://example.test/wb-1" in report
    assert agent.state.job_id == "job-1"
    assert agent.state.crawl_id == "crawl-1"
    assert agent.state.contract_id == contract.contract_id
    assert agent.state.evidence_ids == ["e-1"]
    assert agent.state.paragraphs[0].research.search_history[0].source_keyword == "Acme feedback"


def test_structured_insight_rejects_zero_accepted_evidence(tmp_path):
    agent = _agent(tmp_path)
    contract = _contract()

    with pytest.raises(StructuredCrawlError) as exc_info:
        agent.research_from_crawl_evidence(
            contract=contract,
            job_id="job-1",
            crawl_id="crawl-1",
            contract_id=contract.contract_id,
            evidence_records=[],
            save_report=False,
        )

    assert exc_info.value.code == "NO_RELEVANT_EVIDENCE"


def test_structured_insight_rejects_contract_mismatch(tmp_path):
    agent = _agent(tmp_path)
    contract = _contract()
    evidence = _evidence(contract)
    evidence["contract_id"] = "0" * 64

    with pytest.raises(StructuredCrawlError) as exc_info:
        agent.research_from_crawl_evidence(
            contract=contract,
            job_id="job-1",
            crawl_id="crawl-1",
            contract_id=contract.contract_id,
            evidence_records=[evidence],
            save_report=False,
        )

    assert exc_info.value.code == "CONTRACT_MISMATCH"


def test_structured_insight_rejects_evidence_platform_outside_contract(tmp_path):
    agent = _agent(tmp_path)
    contract = _contract()
    evidence = _evidence(contract)
    evidence["platform"] = "zhihu"

    with pytest.raises(StructuredCrawlError) as exc_info:
        agent.research_from_crawl_evidence(
            contract=contract,
            job_id="job-1",
            crawl_id="crawl-1",
            contract_id=contract.contract_id,
            evidence_records=[evidence],
            save_report=False,
        )

    assert exc_info.value.code == "CONTRACT_MISMATCH"


@pytest.mark.parametrize("job_id,crawl_id", [("", "crawl-1"), ("job-1", "")])
def test_structured_insight_requires_nonempty_task_identity(tmp_path, job_id, crawl_id):
    agent = _agent(tmp_path)
    contract = _contract()

    with pytest.raises(StructuredCrawlError) as exc_info:
        agent.research_from_crawl_evidence(
            contract=contract,
            job_id=job_id,
            crawl_id=crawl_id,
            contract_id=contract.contract_id,
            evidence_records=[_evidence(contract)],
            save_report=False,
        )

    assert exc_info.value.code == "CONTRACT_MISMATCH"
