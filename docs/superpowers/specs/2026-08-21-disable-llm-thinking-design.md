# Disable LLM Thinking Across Active Engines

## Goal

Disable the API provider's default thinking mode for every active BettaFish LLM request by sending this top-level request body field:

```json
{
  "thinking": {
    "type": "disabled"
  }
}
```

The OpenAI Python SDK must receive the provider-specific field through:

```python
extra_body={"thinking": {"type": "disabled"}}
```

## Scope

Apply the parameter to synchronous and streaming chat completion requests in these active code paths:

1. `InsightEngine/llms/base.py`
2. `MediaEngine/llms/base.py`
3. `QueryEngine/llms/base.py`
4. `ReportEngine/llms/base.py`
5. `ForumEngine/llm_host.py`
6. `InsightEngine/tools/keyword_optimizer.py`

For InsightEngine, inject the field at the shared low-level completion call so both normal and streaming requests, including retries, use the same request body.

Do not modify historical or inactive copies such as `base_old1.py`, `base_use.py`, `llm_host_old1.py`, or `llm_host_use.py`.

## Behavior

- Every active request listed above sends `thinking.type=disabled`.
- Existing model names, base URLs, API keys, timeouts, retry policies, prompts, token budgets, and streaming behavior remain unchanged.
- Existing empty-summary evidence guards remain fail-closed.
- Reasoning content is never substituted for report content.
- No new environment variable or runtime configuration switch is introduced.

## Error Handling

Provider errors continue through each Engine's existing exception and retry behavior. The change does not silently retry without the thinking parameter and does not fall back to enabled thinking.

## Verification

Add focused tests using mocked OpenAI clients to assert that:

- synchronous requests contain `extra_body={"thinking": {"type": "disabled"}}`;
- streaming requests contain the same field;
- InsightEngine retries retain the field;
- ForumEngine and the keyword optimizer also send the field;
- inactive backup files remain untouched.

Run the focused tests for all affected Engines, followed by the existing relevant LLM/client test set. A successful direct API smoke test may be run only with the user's configured environment and must not print or persist API keys.

