from types import SimpleNamespace

import pytest

from InsightEngine.llms import base as llm_base


class StatusError(RuntimeError):
    def __init__(self, status_code, message="status failure", retry_after=None):
        super().__init__(message)
        self.status_code = status_code
        headers = {} if retry_after is None else {"retry-after": str(retry_after)}
        self.response = SimpleNamespace(headers=headers)


class SequenceCompletions:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes[min(len(self.calls) - 1, len(self.outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def completion(text="ok"):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
    )


def make_llm(outcomes):
    llm = llm_base.LLMClient(
        api_key="test",
        model_name="test-model",
        base_url="http://example.test/v1",
    )
    completions = SequenceCompletions(outcomes)
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    llm.connection_retry_attempts = 2
    return llm, completions


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
def test_permanent_http_errors_are_not_retried(monkeypatch, status_code):
    monkeypatch.setattr(llm_base.time, "sleep", lambda _delay: None)
    llm, completions = make_llm([StatusError(status_code)])

    with pytest.raises(StatusError):
        llm.invoke("system", "user")

    assert len(completions.calls) == 1


def test_status_code_prevents_400_connection_wording_from_being_retried(monkeypatch):
    monkeypatch.setattr(llm_base.time, "sleep", lambda _delay: None)
    llm, completions = make_llm(
        [StatusError(400, "connection error: data_inspection_failed")]
    )

    with pytest.raises(StatusError):
        llm.invoke("system", "user")

    assert len(completions.calls) == 1


@pytest.mark.parametrize("status_code", [408, 409, 425, 429, 500, 503])
def test_transient_http_errors_retry_until_success(monkeypatch, status_code):
    monkeypatch.setattr(llm_base.time, "sleep", lambda _delay: None)
    llm, completions = make_llm([StatusError(status_code), completion()])

    assert llm.invoke("system", "user") == "ok"
    assert len(completions.calls) == 2


def test_retry_after_header_is_preferred_with_configured_cap():
    llm, _ = make_llm([])
    llm.connection_retry_max_delay = 4.0

    assert llm._retry_delay(0, StatusError(429, retry_after=3)) == 3.0
    assert llm._retry_delay(0, StatusError(429, retry_after=30)) == 4.0
