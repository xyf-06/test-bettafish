from types import SimpleNamespace

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.llms import LLMClient, LLMGenerationResult


def chunk(content=None, finish_reason=None, request_id=None, usage=None):
    choice = SimpleNamespace(
        delta=SimpleNamespace(content=content), finish_reason=finish_reason
    )
    return SimpleNamespace(
        choices=[choice], id=request_id, usage=usage
    )


def usage(input_tokens, output_tokens):
    return SimpleNamespace(
        prompt_tokens=input_tokens, completion_tokens=output_tokens
    )


class CapturingCompletions:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def client_for(response):
    llm = LLMClient(api_key="test", model_name="test-model")
    completions = CapturingCompletions(response)
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return llm, completions


def test_stream_result_preserves_stop_metadata():
    llm, _ = client_for(
        iter((
            chunk("hello ", request_id="request-1"),
            chunk("world", finish_reason="stop", usage=usage(12, 4)),
        ))
    )

    result = llm.stream_invoke_to_result("system", "user")

    assert result == LLMGenerationResult(
        text="hello world",
        finish_reason="stop",
        input_tokens=12,
        output_tokens=4,
        request_id="request-1",
    )


def test_stream_result_reports_length_as_retryable_truncation():
    llm, _ = client_for(iter((chunk("partial"), chunk(finish_reason="length", request_id="req", usage=usage(3, 2)))))

    with pytest.raises(ReportEngineError) as raised:
        llm.stream_invoke_to_result("system", "user")

    assert raised.value.code == "LLM_OUTPUT_TRUNCATED"
    assert raised.value.retryable is True
    assert raised.value.details == {
        "finish_reason": "length",
        "input_tokens": 3,
        "output_tokens": 2,
        "request_id": "req",
    }


@pytest.mark.parametrize(
    ("finish_reason", "code"),
    (("content_filter", "LLM_CONTENT_FILTERED"), ("tool_calls", "LLM_FINISH_REASON_UNKNOWN")),
)
def test_stream_result_rejects_non_success_finish_reasons(finish_reason, code):
    llm, _ = client_for(iter((chunk("partial", finish_reason=finish_reason),)))

    with pytest.raises(ReportEngineError) as raised:
        llm.stream_invoke_to_result("system", "user")

    assert raised.value.code == code
    assert raised.value.retryable is False


def test_stream_result_accepts_missing_finish_reason():
    llm, _ = client_for(iter((chunk("complete", request_id="request-2"),)))

    assert llm.stream_invoke_to_result("system", "user") == LLMGenerationResult(
        text="complete",
        finish_reason=None,
        input_tokens=None,
        output_tokens=None,
        request_id="request-2",
    )


def test_stream_transport_failure_discards_partial_text():
    def broken_stream():
        yield chunk("candidate text")
        raise RuntimeError("network dropped")

    llm, _ = client_for(broken_stream())

    with pytest.raises(ReportEngineError) as raised:
        llm.stream_invoke_to_result("system", "user")

    assert raised.value.code == "LLM_STREAM_INCOMPLETE"
    assert raised.value.retryable is True
    assert "candidate text" not in str(raised.value)
    assert "candidate text" not in str(raised.value.details)


class HTTPError(RuntimeError):
    def __init__(self, status_code=None):
        super().__init__("transport failure")
        self.status_code = status_code


@pytest.mark.parametrize(
    ("status_code", "retryable"),
    ((400, False), (429, True), (503, True), (None, True)),
)
def test_stream_creation_failure_has_status_based_retryability(status_code, retryable):
    llm, _ = client_for(HTTPError(status_code))

    with pytest.raises(ReportEngineError) as raised:
        llm.stream_invoke_to_result("system", "user")

    assert raised.value.code == "LLM_STREAM_INCOMPLETE"
    assert raised.value.retryable is retryable
    assert "transport failure" not in str(raised.value.details)


def test_stream_forwards_controls_and_legacy_string_adapter_disables_thinking():
    llm, completions = client_for(iter((chunk("ok", finish_reason="stop"),)))

    assert llm.stream_invoke_to_string(
        "system",
        "user",
        timeout=4,
        temperature=0.2,
        top_p=0.9,
        presence_penalty=0.1,
        frequency_penalty=0.3,
        max_tokens=123,
    ) == "ok"

    assert completions.calls == [
        {
            "model": "test-model",
            "messages": [
                {"role": "system", "content": "system"},
                {"role": "user", "content": "user"},
            ],
            "timeout": 4,
            "extra_body": {"thinking": {"type": "disabled"}},
            "stream": True,
            "temperature": 0.2,
            "top_p": 0.9,
            "presence_penalty": 0.1,
            "frequency_penalty": 0.3,
            "max_tokens": 123,
            "stream_options": {"include_usage": True},
        }
    ]


def test_stream_invoke_legacy_generator_yields_text_only():
    llm, _ = client_for(iter((chunk("one"), chunk("two", finish_reason="stop"))))

    assert list(llm.stream_invoke("system", "user")) == ["one", "two"]
