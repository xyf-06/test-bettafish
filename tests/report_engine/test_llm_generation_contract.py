from types import SimpleNamespace

import pytest

from ReportEngine.errors import ReportEngineError
from ReportEngine.llms import LLMClient, LLMGenerationResult


def chunk(content=None, finish_reason=None, request_id=None, usage=None):
    choice = SimpleNamespace(
        delta=SimpleNamespace(content=content), finish_reason=finish_reason
    )
    return SimpleNamespace(
        choices=[choice], request_id=request_id, usage=usage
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


class LegacyCompletions:
    def __init__(self, response):
        self.response = response
        self.call = None

    def create(
        self,
        *,
        model,
        messages,
        timeout,
        extra_body,
        stream,
        temperature=None,
        top_p=None,
        presence_penalty=None,
        frequency_penalty=None,
        max_tokens=None,
    ):
        self.call = {
            "model": model,
            "messages": messages,
            "timeout": timeout,
            "extra_body": extra_body,
            "stream": stream,
            "temperature": temperature,
            "top_p": top_p,
            "presence_penalty": presence_penalty,
            "frequency_penalty": frequency_penalty,
            "max_tokens": max_tokens,
        }
        return self.response


class StreamWithResponse:
    def __init__(self, chunks, headers):
        self._chunks = chunks
        self.response = SimpleNamespace(headers=headers)

    def __iter__(self):
        return iter(self._chunks)


def client_for(response):
    llm = LLMClient(api_key="test", model_name="test-model")
    completions = CapturingCompletions(response)
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return llm, completions


def test_stream_uses_extra_body_for_legacy_openai_stream_options():
    llm = LLMClient(api_key="test", model_name="test-model")
    completions = LegacyCompletions(iter((chunk("ok", finish_reason="stop"),)))
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    options = {"include_usage": False, "provider_flag": "enabled"}

    assert (
        llm.stream_invoke_to_string("system", "user", stream_options=options)
        == "ok"
    )
    assert options == {"include_usage": False, "provider_flag": "enabled"}
    assert completions.call["extra_body"] == {
        "thinking": {"type": "disabled"},
        "stream_options": {"include_usage": False, "provider_flag": "enabled"},
    }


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


def test_stream_result_prefers_http_request_id_over_completion_id():
    first = chunk("hello")
    first.id = "chatcmpl-1"
    first._request_id = "req-http-1"
    llm, _ = client_for(iter((first, chunk(finish_reason="stop"))))

    result = llm.stream_invoke_to_result("system", "user")

    assert result.request_id == "req-http-1"


def test_stream_result_uses_response_header_request_id_over_chunk_fallback():
    chunk_with_fallback = chunk("hello", request_id="req-chunk-1")
    stream = StreamWithResponse(
        (chunk_with_fallback, chunk(finish_reason="stop")),
        {"x-request-id": "req-header-1"},
    )
    llm, _ = client_for(stream)

    result = llm.stream_invoke_to_result("system", "user")

    assert result.request_id == "req-header-1"


def test_stream_length_error_uses_response_header_request_id():
    stream = StreamWithResponse(
        (chunk("partial"), chunk(finish_reason="length", usage=usage(3, 2))),
        {"X-Request-ID": "req-header-1"},
    )
    llm, _ = client_for(stream)

    with pytest.raises(ReportEngineError) as raised:
        llm.stream_invoke_to_result("system", "user")

    assert raised.value.details["request_id"] == "req-header-1"


def test_stream_result_does_not_treat_completion_id_as_request_id():
    completion = chunk("hello")
    completion.id = "chatcmpl-1"
    llm, _ = client_for(iter((completion,)))

    assert llm.stream_invoke_to_result("system", "user").request_id is None


def test_stream_result_reports_length_as_retryable_truncation():
    final = chunk(
        finish_reason="length",
        usage=usage(3, 2),
    )
    final.id = "chatcmpl-1"
    final._request_id = "req-http-1"
    llm, _ = client_for(iter((chunk("partial"), final)))

    with pytest.raises(ReportEngineError) as raised:
        llm.stream_invoke_to_result("system", "user")

    assert raised.value.code == "LLM_OUTPUT_TRUNCATED"
    assert raised.value.retryable is True
    assert raised.value.details == {
        "finish_reason": "length",
        "input_tokens": 3,
        "output_tokens": 2,
        "request_id": "req-http-1",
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


@pytest.mark.parametrize(
    "chunk_usage",
    (
        usage(0, 0),
        {"prompt_tokens": 0, "completion_tokens": 0},
        {"input_tokens": 0, "output_tokens": 0},
    ),
)
def test_stream_result_preserves_zero_usage_counts(chunk_usage):
    llm, _ = client_for(iter((chunk("complete", usage=chunk_usage),)))

    result = llm.stream_invoke_to_result("system", "user")

    assert result.input_tokens == 0
    assert result.output_tokens == 0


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
