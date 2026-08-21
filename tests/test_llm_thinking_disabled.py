from importlib import import_module
from types import SimpleNamespace

import pytest

from ForumEngine.llm_host import ForumHost
from InsightEngine.tools.keyword_optimizer import KeywordOptimizer


DISABLED_THINKING = {"thinking": {"type": "disabled"}}
ENGINE_CLIENT_MODULES = (
    "InsightEngine.llms.base",
    "MediaEngine.llms.base",
    "QueryEngine.llms.base",
    "ReportEngine.llms.base",
)


class CapturingCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("stream"):
            chunk = SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content="ok"))]
            )
            return iter((chunk,))
        message = SimpleNamespace(content="ok")
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class FlakyCompletions(CapturingCompletions):
    def create(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            raise RuntimeError("connection error")
        message = SimpleNamespace(content="ok")
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def capturing_client(completions):
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


@pytest.mark.parametrize("module_name", ENGINE_CLIENT_MODULES)
def test_engine_llm_clients_disable_thinking_for_sync_and_stream(module_name):
    llm_class = import_module(module_name).LLMClient
    llm = llm_class(
        api_key="test",
        model_name="test-model",
        base_url="http://example.test/v1",
    )
    completions = CapturingCompletions()
    llm.client = capturing_client(completions)

    assert llm.invoke("system", "user") == "ok"
    assert llm.stream_invoke_to_string("system", "user") == "ok"

    assert len(completions.calls) == 2
    assert all(call["extra_body"] == DISABLED_THINKING for call in completions.calls)


def test_insight_retry_keeps_thinking_disabled():
    llm_class = import_module("InsightEngine.llms.base").LLMClient
    llm = llm_class(
        api_key="test",
        model_name="test-model",
        base_url="http://example.test/v1",
    )
    llm.connection_retry_attempts = 1
    llm.connection_retry_initial_delay = 0
    llm.connection_retry_max_delay = 0
    completions = FlakyCompletions()
    llm.client = capturing_client(completions)

    assert llm.invoke("system", "user") == "ok"
    assert len(completions.calls) == 2
    assert all(call["extra_body"] == DISABLED_THINKING for call in completions.calls)


def test_forum_host_disables_thinking():
    host = ForumHost(
        api_key="test",
        base_url="http://example.test/v1",
        model_name="test-model",
    )
    completions = CapturingCompletions()
    host.client = capturing_client(completions)

    result = host._call_qwen_api("system", "user")

    assert result == {"success": True, "content": "ok"}
    assert completions.calls[0]["extra_body"] == DISABLED_THINKING


def test_keyword_optimizer_disables_thinking():
    optimizer = KeywordOptimizer(
        api_key="test",
        base_url="http://example.test/v1",
        model_name="test-model",
    )
    completions = CapturingCompletions()
    optimizer.client = capturing_client(completions)

    result = optimizer._call_qwen_api("system", "user")

    assert result == {"success": True, "content": "ok"}
    assert completions.calls[0]["extra_body"] == DISABLED_THINKING
