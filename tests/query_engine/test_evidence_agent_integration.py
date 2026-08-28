import json
from pathlib import Path
from types import SimpleNamespace

from QueryEngine import agent as agent_module
from QueryEngine.agent import DeepSearchAgent
from QueryEngine.evidence.store import JobArtifactStore
from QueryEngine.tools.search import SearchResult, TavilyResponse


class FakeAgency:
    def _response(self, query):
        return TavilyResponse(
            query=query,
            results=[SearchResult(
                title="Acme official and user report",
                url="https://example.test/acme",
                content="Acme features are documented and users discuss Acme feedback.",
                score=0.9,
            )],
        )

    def basic_search_news(self, query, max_results=10):
        return self._response(query)

    def search_sources(self, query, max_results=10, include_domains=None):
        return self._response(query)


class FakeLLM:
    def __init__(self):
        self.calls = []

    def get_model_info(self):
        return {"model": "fake"}

    def stream_invoke_to_string(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        if "claims" in system_prompt:
            payload = json.loads(user_prompt)
            evidence_id = payload["evidence"][0]["evidence_id"]
            return json.dumps({
                "claims": [{
                    "category": "fact",
                    "statement": "Acme has documented features.",
                    "evidence_ids": [evidence_id],
                    "confidence": 0.9,
                    "metadata": {"named_entities": ["Acme"]},
                }]
            })
        return json.dumps({
            "report_title": "Acme evidence report",
            "paragraphs": [{"title": "功能与事实", "content": "核验 Acme 的功能事实"}],
        })


def test_research_uses_evidence_pipeline_and_publishes_atomic_artifacts(tmp_path, monkeypatch):
    store = JobArtifactStore(tmp_path, "job-query-test")
    class StoreFactory:
        @classmethod
        def from_environment(cls, _project_root):
            return store

        def __new__(cls, *args, **kwargs):
            return store

    monkeypatch.setattr(agent_module, "JobArtifactStore", StoreFactory)

    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(
        EVIDENCE_PIPELINE_ENABLED=True,
        OFFICIAL_SOURCE_DOMAINS="",
        PUBLIC_DISCUSSION_DOMAINS="",
        OFFICIAL_FETCH_TIMEOUT_SEC=1,
        OUTPUT_DIR=str(tmp_path),
        SAVE_INTERMEDIATE_STATES=True,
    )
    agent.llm_client = FakeLLM()
    agent.search_agency = FakeAgency()
    agent.state = None
    progress = []

    report = agent.research("分析 Acme 的功能和反馈", progress_callback=lambda p, m: progress.append((p, m)))

    assert "Acme has documented features." in report
    assert store.report_path.exists()
    assert store.evidence_path.exists()
    assert store.claims_path.exists()
    assert store.validation_path.exists()
    assert store.state_path.exists()
    assert agent.state.is_completed is True
    assert agent.state.is_all_paragraphs_completed() is True
    assert agent.state.query_contract["topic"] == "Acme"
    assert json.loads(store.state_path.read_text(encoding="utf-8"))["is_completed"] is True
    assert progress[-1][0] == 100


def test_query_page_uses_public_research_entrypoint():
    source = Path("SingleEngineApp/query_engine_streamlit_app.py").read_text(encoding="utf-8")

    assert "agent.research(query, progress_callback=on_progress)" in source
    assert "agent._generate_report_structure(query)" not in source
    assert "agent._reflection_loop(index)" not in source
