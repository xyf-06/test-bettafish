# Disable LLM Thinking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Send `thinking.type=disabled` with every active BettaFish chat completion request so provider-default reasoning cannot consume the response budget and leave report content empty.

**Architecture:** Keep the change at the OpenAI SDK request boundary. The four Engine `LLMClient` implementations inject the provider-specific field into synchronous and streaming requests, while ForumEngine and the Insight keyword optimizer inject it into their direct completion calls. Focused fake-client tests inspect outgoing keyword arguments without making network requests.

**Tech Stack:** Python 3.10+, OpenAI Python SDK, pytest

---

## File Map

- Create `tests/test_llm_thinking_disabled.py`: request-capture regression tests for all active LLM call paths.
- Modify `InsightEngine/llms/base.py`: inject disabled thinking once in the shared retry-aware completion boundary.
- Modify `MediaEngine/llms/base.py`: inject disabled thinking in synchronous and streaming requests.
- Modify `QueryEngine/llms/base.py`: inject disabled thinking in synchronous and streaming requests.
- Modify `ReportEngine/llms/base.py`: inject disabled thinking in synchronous and streaming requests.
- Modify `ForumEngine/llm_host.py`: inject disabled thinking in the active host completion request.
- Modify `InsightEngine/tools/keyword_optimizer.py`: inject disabled thinking in the active optimizer completion request.

Historical `*_old1.py` and `*_use.py` files are outside the change set.

### Task 1: Cover And Update The Four Engine LLM Clients

**Files:**
- Create: `tests/test_llm_thinking_disabled.py`
- Modify: `InsightEngine/llms/base.py:101-112`
- Modify: `MediaEngine/llms/base.py:78-84,120-126`
- Modify: `QueryEngine/llms/base.py:75-81,117-123`
- Modify: `ReportEngine/llms/base.py:68-74,104-110`

- [ ] **Step 1: Write failing synchronous, streaming, and retry tests**

Create `tests/test_llm_thinking_disabled.py` with:

```python
from importlib import import_module
from types import SimpleNamespace

import pytest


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
```

- [ ] **Step 2: Run the tests and verify they fail for the missing field**

Run:

```powershell
python -m pytest tests/test_llm_thinking_disabled.py -v
```

Expected: the five tests fail with `KeyError: 'extra_body'` or an equivalent assertion failure showing that the request did not send disabled thinking.

- [ ] **Step 3: Add the minimal request parameter to the four clients**

In `InsightEngine/llms/base.py`, update the shared request inside `_create_completion_with_retry`:

```python
return self.client.chat.completions.create(
    model=self.model_name,
    messages=messages,
    timeout=timeout,
    extra_body={"thinking": {"type": "disabled"}},
    **extra_params,
)
```

In both the synchronous and streaming `chat.completions.create` calls in each of `MediaEngine/llms/base.py`, `QueryEngine/llms/base.py`, and `ReportEngine/llms/base.py`, add the same request keyword before `**extra_params`:

```python
extra_body={"thinking": {"type": "disabled"}},
```

- [ ] **Step 4: Run the focused client tests and verify they pass**

Run:

```powershell
python -m pytest tests/test_llm_thinking_disabled.py -v
```

Expected: `5 passed`.

- [ ] **Step 5: Commit the four-client change**

```powershell
git add -- tests/test_llm_thinking_disabled.py InsightEngine/llms/base.py MediaEngine/llms/base.py QueryEngine/llms/base.py ReportEngine/llms/base.py
git commit -m "fix: disable thinking in engine LLM clients"
```

### Task 2: Cover And Update Direct Forum And Optimizer Calls

**Files:**
- Modify: `tests/test_llm_thinking_disabled.py`
- Modify: `ForumEngine/llm_host.py:221-230`
- Modify: `InsightEngine/tools/keyword_optimizer.py:208-216`

- [ ] **Step 1: Add failing direct-call tests**

Append to `tests/test_llm_thinking_disabled.py`:

```python
from ForumEngine.llm_host import ForumHost
from InsightEngine.tools.keyword_optimizer import KeywordOptimizer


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
```

- [ ] **Step 2: Run only the new tests and verify they fail**

Run:

```powershell
python -m pytest tests/test_llm_thinking_disabled.py::test_forum_host_disables_thinking tests/test_llm_thinking_disabled.py::test_keyword_optimizer_disables_thinking -v
```

Expected: both tests fail because `extra_body` is absent.

- [ ] **Step 3: Add the minimal request parameter to both direct calls**

In the active completion calls in `ForumEngine/llm_host.py` and `InsightEngine/tools/keyword_optimizer.py`, add:

```python
extra_body={"thinking": {"type": "disabled"}},
```

Keep all existing model, message, temperature, and top-p arguments unchanged.

- [ ] **Step 4: Run the complete focused test file**

Run:

```powershell
python -m pytest tests/test_llm_thinking_disabled.py -v
```

Expected: `7 passed`.

- [ ] **Step 5: Commit the direct-call change**

```powershell
git add -- tests/test_llm_thinking_disabled.py ForumEngine/llm_host.py InsightEngine/tools/keyword_optimizer.py
git commit -m "fix: disable thinking in direct LLM calls"
```

### Task 3: Regression And Scope Verification

**Files:**
- Verify: all files changed in Tasks 1 and 2
- Verify unchanged: `InsightEngine/llms/base_old1.py`, `InsightEngine/llms/base_use.py`, `ForumEngine/llm_host_old1.py`, `ForumEngine/llm_host_use.py`

- [ ] **Step 1: Run focused and existing Insight LLM tests**

Run:

```powershell
python -m pytest tests/test_llm_thinking_disabled.py tests/test_insight_llm_context_guard.py -v
```

Expected: all tests pass.

- [ ] **Step 2: Run the relevant Engine test suite**

Run:

```powershell
python -m pytest tests/test_insight_theme_anchor.py tests/test_queryengine_theme_anchor.py tests/test_structured_insight_evidence.py -v
```

Expected: all tests pass. Any unrelated environment-dependent failure must be reported separately and must not be hidden by changing the thinking parameter behavior.

- [ ] **Step 3: Verify every active completion call sends disabled thinking**

Run:

```powershell
rg -n -U "chat\.completions\.create\([\s\S]{0,500}extra_body=\{\"thinking\": \{\"type\": \"disabled\"\}\}" InsightEngine/llms/base.py MediaEngine/llms/base.py QueryEngine/llms/base.py ReportEngine/llms/base.py ForumEngine/llm_host.py InsightEngine/tools/keyword_optimizer.py
```

Expected: each active `chat.completions.create` call in scope is matched.

- [ ] **Step 4: Verify inactive copies were not modified**

Run:

```powershell
git diff --exit-code HEAD~2 -- InsightEngine/llms/base_old1.py InsightEngine/llms/base_use.py ForumEngine/llm_host_old1.py ForumEngine/llm_host_use.py
```

Expected: no output and exit code `0`.

- [ ] **Step 5: Inspect final scope**

Run:

```powershell
git diff --stat HEAD~2..HEAD
git status --short
```

Expected: the two implementation commits contain only the seven implementation/test files listed above. Pre-existing unrelated worktree changes may remain and must not be staged or reverted.

