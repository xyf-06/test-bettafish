from types import SimpleNamespace

import pytest

from QueryEngine.llms.base import LLMClient, LLMTruncatedResponse


def _client_with_stream(stream):
    client = object.__new__(LLMClient)
    client.model_name = "fake"
    client.timeout = 1
    client.last_response_metadata = {}
    client.client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **_kwargs: stream)
        )
    )
    return client


def test_stream_records_request_metadata_and_rejects_length_truncation():
    class Stream:
        id = "req_query_1"

        def __iter__(self):
            return iter([
            SimpleNamespace(
                id="req_query_1",
                choices=[SimpleNamespace(
                    delta=SimpleNamespace(content="partial"), finish_reason=None
                )],
                usage=None,
            ),
            SimpleNamespace(
                id="req_query_1",
                choices=[SimpleNamespace(
                    delta=SimpleNamespace(content=None), finish_reason="length"
                )],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=20, total_tokens=30),
            ),
            ])

    stream = Stream()
    client = _client_with_stream(stream)

    with pytest.raises(LLMTruncatedResponse):
        client.stream_invoke_to_string("system", "user")

    metadata = client.get_last_response_metadata()
    assert metadata["request_id"] == "req_query_1"
    assert metadata["finish_reason"] == "length"
    assert metadata["usage"]["total_tokens"] == 30
