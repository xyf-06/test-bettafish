from pathlib import Path

import pytest

from ReportEngine.agent import ReportAgent
from ReportEngine.llms.base import LLMGenerationResult
from ReportEngine.utils.config import Settings


CUSTOM_TEMPLATE = "# 新品报告\n## 1.0 用户反馈\n## 2.0 年龄分布"
VALID_SECTION = (
    '{"section_id":"1.0","title":"用户反馈","blocks":['
    '{"type":"fact","text":"存在可追溯的用户反馈。","source_refs":["I1"]}'
    '],"table_requests":[],"chart_requests":[]}'
)


class ScriptedLLM:
    def __init__(self, responses):
        self.responses = list(responses)

    def stream_invoke_to_result(self, *_args, **_kwargs):
        if not self.responses:
            raise AssertionError("unexpected LLM invocation")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def get_model_info(self):
        return {"provider": "test", "model": "scripted", "api_base": "test"}


@pytest.fixture
def complete_script():
    return [LLMGenerationResult(VALID_SECTION, "stop", 50, 20, "req-ok")]


@pytest.fixture
def failing_script():
    return [LLMGenerationResult("{", "stop", 50, 20, "req-bad")]


@pytest.fixture
def agent_factory(tmp_path, monkeypatch):
    monkeypatch.setattr(ReportAgent, "_setup_logging", lambda self: None)

    def build(script, output_dir=None):
        monkeypatch.setattr(
            ReportAgent, "_initialize_llm", lambda self: ScriptedLLM(script)
        )
        config = Settings(
            REPORT_ENGINE_API_KEY="test",
            REPORT_ENGINE_MODEL_NAME="test-model",
            OUTPUT_DIR=str(output_dir or tmp_path),
            REPORT_ENGINE_SECTION_MAX_REGENERATIONS=0,
            REPORT_ENGINE_SECTION_MAX_NETWORK_RETRIES=0,
        )
        return ReportAgent(config)

    return build
