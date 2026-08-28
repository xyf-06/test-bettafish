# Generic Query Contract Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Insight research topic handling generic and contract-driven so new topics do not require adding a hard-coded entity rule, while preserving backward compatibility for existing free-text jobs.

**Architecture:** The MCP boundary accepts an optional validated `query_contract`; when present, Insight uses that immutable contract for MindSpider, database search, topic filtering, and final formatting. `QueryContract.from_query()` remains a compatibility parser only: it recognizes explicit generic syntax and fails closed on ambiguity instead of truncating the prompt. The existing entity rules become optional alias enrichment, not the primary topic-recognition mechanism.

**Tech Stack:** Python, dataclasses, MCP JSON schemas, pytest/unittest, SQLAlchemy text queries, MySQL/PostgreSQL-compatible query generation.

---

**Risk adjustments:** Preserve valid legacy free-text jobs, but never silently invent a topic for ambiguous input. Represent ambiguity with a typed `QueryContractAmbiguousError` carrying machine-readable code `QUERY_CONTRACT_AMBIGUOUS`; MCP entry points catch it and return a user-facing validation response that includes the standard `主题仅限 XX` form. Mark explicit contracts as `contract_source="explicit"` and legacy parsing as `contract_source="legacy_text"` for rollout telemetry. Before removing the old truncation fallback, run the strict parser in shadow mode and record `resolved`, `fallback_only`, and `ambiguous` outcomes; only make strict rejection the default after the observed legacy ambiguity rate is acceptable. Treat `crawl_contracts.py` as the single schema/validation source; both MCP frontends, async job serialization, and `InsightEngine/agent.py` must consume that contract instead of defining local variants.

**Rollout order:** Release the contract payload/error type and realtime provenance tests first without changing valid-topic behavior. Then enable explicit `query_contract` injection in MCP/Insight, followed by the final-formatting contract fix. Run the strict parser in shadow mode beside the legacy parser and emit counters for `explicit`, `quoted`, `generic_boundary`, `known_entity`, `legacy_fallback`, and `ambiguous` outcomes. Turn on strict ambiguity rejection only after telemetry confirms legacy valid prompts still resolve; keep the friendly MCP validation response as the compatibility path. Run the existing-entity regression suite before enabling the new parser for all free-text jobs.

### Task 1: Add a JSON-safe contract payload and strict topic boundary

**Files:**
- Modify: `InsightEngine/utils/query_contract.py:13-112`
- Test: `tests/test_query_contract_boundary.py`

- [ ] **Step 1: Write failing contract serialization and ambiguity tests**

Create `tests/test_query_contract_boundary.py`:

```python
import pytest

from InsightEngine.utils.query_contract import (
    QueryContract,
    QueryContractAmbiguousError,
)


def test_filter_payload_contains_only_json_safe_contract_fields():
    contract = QueryContract.from_components(
        original_query="研究说明",
        topic="Acme汽车",
        topic_aliases=("Acme SUV",),
        facets=("反馈",),
        platforms=("zhihu",),
        date_range={"start": "2025-01-01", "end": "2025-12-31"},
    )

    payload = contract.to_filter_payload()

    assert payload == {
        "contract_id": contract.contract_id,
        "contract_version": contract.contract_version,
        "original_query": "研究说明",
        "topic": "Acme汽车",
        "topic_aliases": ["Acme SUV"],
        "facets": ["反馈"],
    }


def test_explicit_topic_boundary_is_generic_and_does_not_need_entity_whitelist():
    contract = QueryContract.from_query(
        "研究主题仅限 Acme汽车，覆盖 Acme SUV。只分析公开反馈。"
    )

    assert contract.topic == "Acme汽车"
    assert "Acme SUV" in contract.topic_aliases


def test_ambiguous_long_prompt_does_not_silently_truncate_to_thirty_chars():
    with pytest.raises(QueryContractAmbiguousError, match="QUERY_CONTRACT_AMBIGUOUS"):
        QueryContract.from_query(
            "请研究一个对象并结合平台数据、时间范围、交付要求生成详细报告，"
            "但没有明确写出主题。"
        )
```

- [ ] **Step 2: Run the focused tests and verify they fail**

Run:

```powershell
pytest -q tests/test_query_contract_boundary.py
```

Expected: FAIL because `to_filter_payload()` and generic explicit-boundary parsing do not exist, and the current fallback truncates the prompt.

- [ ] **Step 3: Implement the minimal contract boundary**

In `QueryContract`, add:

```python
def to_filter_payload(self) -> dict:
    return {
        "contract_id": self.contract_id,
        "contract_version": self.contract_version,
        "original_query": self.original_query,
        "topic": self.topic,
        "topic_aliases": list(self.topic_aliases),
        "facets": list(self.facets),
    }
```

Update `from_query()` in this order:

1. Match a generic `主题仅限 X` boundary and strip `品牌整体`/`整体` suffixes.
2. Otherwise use the first quoted phrase.
3. Otherwise use a short first non-instruction line only when it contains no report/process prose.
4. If no unique topic is found, raise `QueryContractAmbiguousError` with code `QUERY_CONTRACT_AMBIGUOUS`.

Delete the successful `compact[:30]` fallback from `_fallback_topic()`. Keep `_KNOWN_ENTITY_RULES` only as an optional alias/facet enrichment path after a topic has already been identified.

- [ ] **Step 4: Run the focused tests and verify they pass**

Run:

```powershell
pytest -q tests/test_query_contract_boundary.py tests/test_query_contract_brand_extractor.py tests/test_insight_theme_anchor.py
```

Expected: PASS.

- [ ] **Step 5: Commit the contract boundary**

```powershell
git add InsightEngine/utils/query_contract.py tests/test_query_contract_boundary.py
git commit -m "feat: make query contract extraction generic and fail closed"
```

### Task 2: Accept the contract at the Insight API and MCP async boundary

**Files:**
- Modify: `InsightEngine/agent.py:565-623`
- Modify: `mcp_server/bettafish_async_jobs.py:161-200,224-364,403-484,487-518`
- Modify: `mcp_server/crawl_contracts.py:70-160,193-254`
- Modify: `mcp_server/bettafish_mcp.py:301-415,460-505`
- Modify: `mcp_server/bettafish_mcp_streamable_http.py:439-559,645-677`
- Test: `tests/test_insight_contract_injection.py`
- Test: `tests/test_mcp_tool_registry_parity.py`

- [ ] **Step 1: Write failing API and schema tests**

Create `tests/test_insight_contract_injection.py`:

```python
from types import SimpleNamespace

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.utils.query_contract import (
    QueryContract,
    QueryContractAmbiguousError,
)


def test_research_uses_supplied_contract_without_reparsing_query():
    agent = object.__new__(DeepSearchAgent)
    agent.query_contract = None
    agent.state = SimpleNamespace()
    contract = QueryContract.from_components(
        original_query="long report instruction",
        topic="Acme汽车",
        topic_aliases=("Acme SUV",),
        facets=("反馈",),
    )

    # The implementation test should exercise the initialization helper used by research.
    agent._initialize_research_contract("long report instruction", contract)

    assert agent.query_contract is contract
    assert agent.state.query == contract.original_query


def test_legacy_research_without_contract_keeps_using_from_query():
    contract = QueryContract.from_query("研究主题仅限 Acme汽车，覆盖 Acme SUV")
    assert contract.topic == "Acme汽车"


def test_ambiguous_legacy_input_has_a_machine_readable_error():
    try:
        QueryContract.from_query("请结合平台数据生成一份详细研究报告，但未提供研究对象")
    except QueryContractAmbiguousError as exc:
        assert exc.code == "QUERY_CONTRACT_AMBIGUOUS"
        assert "主题仅限 XX" in str(exc)
    else:
        raise AssertionError("ambiguous legacy input must fail closed")
```

Extend the MCP schema parity test to assert that `start_engine` accepts optional `query_contract` with the same fields and limits as `start_crawl`.

- [ ] **Step 2: Run the focused tests and verify they fail**

Run:

```powershell
pytest -q tests/test_insight_contract_injection.py tests/test_mcp_tool_registry_parity.py
```

Expected: FAIL because `research()` and the async job payload only accept `query`.

- [ ] **Step 3: Add contract injection to Insight**

Change the signature to:

```python
def research(
    self,
    query: str,
    *,
    query_contract: Optional[QueryContract] = None,
    save_report: bool = True,
) -> str:
```

At the beginning of `research()`:

```python
self.query_contract = query_contract or QueryContract.from_query(query)
self.state = State(query=self.query_contract.original_query)
```

Do not call `QueryContract.from_query()` again after this point. All downstream helpers use `self.query_contract`.

- [ ] **Step 4: Pass an optional structured contract through MCP jobs**

Add `query_contract` to the async job payload and generated child script. Validate it with the same rules already used by `parse_start_crawl_request()` in `mcp_server/crawl_contracts.py`, then reconstruct it with `QueryContract.from_components()` inside the child process.

The generated Insight call must become:

```python
result = agent.research(
    query,
    query_contract=query_contract,
    save_report=save_report,
)
```

Keep `query_contract` optional for existing callers. For an Insight job without a contract, pre-parse the legacy query before spawning the worker and record `contract_source="legacy_text"`. Catch `QueryContractAmbiguousError` in the MCP boundary and return a structured validation response with code `QUERY_CONTRACT_AMBIGUOUS` and the remediation text `请按“主题仅限 XX”提供研究主题，或传入 query_contract` instead of starting a worker that will fail with a traceback. Reject `query_contract` for `query` and `media` engines with a clear validation error; do not silently reinterpret it.

Update both MCP frontends and their `start_engine` schemas/handlers so they expose the same optional contract shape.

Add contract round-trip tests covering all five runtime boundaries: JSON request schema, stdio handler, streamable HTTP handler, `.mcp_jobs/<job_id>.json`, and worker-side `QueryContract.from_components()` reconstruction. A missing field must fail before the worker starts with one structured `INVALID_QUERY_CONTRACT`/`QUERY_CONTRACT_AMBIGUOUS` response, not with a Python `TypeError` or a late deserialization traceback.

- [ ] **Step 5: Run MCP and Insight tests**

Run:

```powershell
pytest -q tests/test_insight_contract_injection.py tests/test_mcp_tool_registry_parity.py tests/test_crawl_contracts.py tests/test_async_job_report_paths.py
```

Expected: PASS.

- [ ] **Step 6: Commit the structured boundary**

```powershell
git add InsightEngine/agent.py mcp_server/bettafish_async_jobs.py mcp_server/crawl_contracts.py mcp_server/bettafish_mcp.py mcp_server/bettafish_mcp_streamable_http.py tests/test_insight_contract_injection.py tests/test_mcp_tool_registry_parity.py
git commit -m "feat: pass immutable query contracts through Insight jobs"
```

### Task 3: Use one contract for search history and final formatting

**Files:**
- Modify: `InsightEngine/agent.py:1211-1228`
- Modify: `InsightEngine/nodes/formatting_node.py:91-107`
- Test: `tests/test_insight_topic_filter.py`
- Test: `tests/test_insight_evidence_guard.py`

- [ ] **Step 1: Add a regression test for the 80-to-0 failure**

Add to `tests/test_insight_topic_filter.py`:

```python
def test_final_report_reuses_full_topic_contract_instead_of_reparsing_anchor():
    formatter = ReportFormattingNode(ExplodingLLM())
    report = formatter.run([
        {
            "title": "小米汽车反馈",
            "paragraph_latest_state": "小米SU7用户反馈。[S1]",
            "topic_contract": {
                "topic": "小米汽车",
                "topic_aliases": ["小米SU7", "SU7", "YU7"],
                "facets": ["反馈"],
                "original_query": "研究主题仅限小米汽车，覆盖 SU7、YU7",
            },
            "evidence_sources": [
                {
                    "title": "小米SU7用户反馈",
                    "content": "小米SU7用户反馈。",
                    "source_keyword": "覆盖 SU7 反馈",
                }
            ],
        }
    ])

    assert "小米SU7用户反馈" in report
```

Add a compatibility test where only `topic_anchor`, `topic_aliases`, and `facets` exist; it must still filter using a reconstructed dictionary rather than skipping filtering.

- [ ] **Step 2: Run the tests and verify the regression fails**

Run:

```powershell
pytest -q tests/test_insight_topic_filter.py tests/test_insight_evidence_guard.py
```

Expected: the new Xiaomi regression fails under the current `topic_anchor`-only final filter.

- [ ] **Step 3: Pass the serialized contract from the agent**

In `_generate_final_report()`, replace separate topic fields with:

```python
"topic_contract": self._query_contract().to_filter_payload(),
```

Keep `topic_anchor` temporarily for old consumers only if existing tests require it.

- [ ] **Step 4: Add a compatibility resolver in the formatter**

In `ReportFormattingNode.run()`:

```python
filter_contract = paragraph.get("topic_contract")
if not filter_contract:
    filter_contract = {
        "topic": paragraph.get("topic_anchor") or paragraph.get("query") or "",
        "topic_aliases": paragraph.get("topic_aliases") or [],
        "facets": paragraph.get("facets") or [],
        "original_query": paragraph.get("original_query") or "",
    }

if filter_contract.get("topic"):
    evidence_sources = filter_topic_relevant_sources(
        evidence_sources,
        filter_contract,
    )
```

If a non-empty evidence list becomes empty, raise an explicit error containing the contract topic and before/after counts. Do not emit the generic “no search_history” message for this case.

- [ ] **Step 5: Run all evidence tests**

Run:

```powershell
pytest -q tests/test_insight_topic_filter.py tests/test_insight_evidence_guard.py tests/test_structured_insight_evidence.py
```

Expected: PASS, including the original off-topic filtering tests and the new regression.

- [ ] **Step 6: Commit the filtering fix**

```powershell
git add InsightEngine/agent.py InsightEngine/nodes/formatting_node.py tests/test_insight_topic_filter.py tests/test_insight_evidence_guard.py
git commit -m "fix: reuse the immutable topic contract during final formatting"
```

### Task 4: Enforce this-run database provenance and publication dates

**Files:**
- Modify: `InsightEngine/tools/search.py:424-578`
- Modify: `InsightEngine/utils/mindspider_prefetch.py:243-258,378-395`
- Modify: `InsightEngine/utils/query_contract.py:21-36,64-83`
- Test: `tests/test_insight_realtime_query.py`

- [ ] **Step 1: Write SQL and timestamp regression tests**

Create `tests/test_insight_realtime_query.py` with a mocked `_execute_query` and assert that the generated parent SQL contains `last_modify_ts` and `source_keyword` joined by `AND`, not `OR`.

Also test that `run_mindspider_prefetch()` emits `started_at` and `finished_at` with sub-second precision and that a contract date range is preserved.

- [ ] **Step 2: Run the tests and verify they fail**

Run:

```powershell
pytest -q tests/test_insight_realtime_query.py
```

Expected: FAIL because the current SQL joins metadata clauses with `OR` and timestamps are emitted with `timespec="seconds"`.

- [ ] **Step 3: Change the realtime metadata predicate**

In `search_topic_realtime()` require both provenance fields when strict realtime mode is active, and build:

```python
where_clause = (
    f"({' AND '.join(meta_clauses)}) "
    f"AND ({' OR '.join(topic_clauses)})"
)
```

Do not use a table that has neither `last_modify_ts` nor `source_keyword` as realtime evidence. Preserve comment selection by selected parent IDs and the existing comment time window.

- [ ] **Step 4: Preserve timestamp precision**

Use `datetime.now().isoformat(timespec="milliseconds")` or full microseconds for prefetch metadata. Ensure the query parser accepts that precision.

- [ ] **Step 5: Add publication-date filtering**

Parse `date_range` into the contract at the MCP boundary and apply platform-specific publication fields (`created_time`, `create_time`, `time`, or equivalent) in the parent query. Keep crawl-time metadata and publication-time constraints separate; both must pass for a report constrained to a publication window.

- [ ] **Step 6: Run database and integration tests**

Run:

```powershell
pytest -q tests/test_insight_realtime_query.py tests/test_structured_evidence_integration.py tests/test_sqlalchemy_evidence_backend.py
```

Expected: PASS.

- [ ] **Step 7: Commit provenance enforcement**

```powershell
git add InsightEngine/tools/search.py InsightEngine/utils/mindspider_prefetch.py InsightEngine/utils/query_contract.py tests/test_insight_realtime_query.py
git commit -m "fix: enforce realtime crawl and publication evidence boundaries"
```

### Task 5: Verify unseen topics and rollout behavior

**Files:**
- Modify: `tests/test_insight_theme_anchor.py`
- Modify: `tests/test_insight_realtime_keywords.py`
- Modify: `docs/structured-crawl-platform-fix-implementation-report.md` only if behavior documentation is maintained there

- [ ] **Step 1: Add parameterized unseen-topic coverage**

Cover at least these topics without adding entity rules:

```python
(
    ("研究主题仅限 比亚迪汽车，覆盖 海豹、汉。", "比亚迪汽车"),
    ("研究主题仅限 华为手机，覆盖 Mate、Pura。", "华为手机"),
    ("研究主题仅限 某区域台风，分析公开反馈。", "某区域台风"),
    ("研究主题仅限 Acme汽车，覆盖 Acme SUV。", "Acme汽车"),
)
```

Assert that each topic becomes the contract topic and that the full original prompt never appears as a crawl keyword.

- [ ] **Step 2: Add compatibility assertions for existing entity rules**

Keep regression assertions for the existing `詹记`, `瑞幸`, `苹果手机`, and `人工智能` prompts. Assert both the topic and the current aliases/facets, then add a new unseen-topic case without modifying `_KNOWN_ENTITY_RULES`. This proves the registry remains enrichment logic rather than becoming a growing whitelist.

- [ ] **Step 3: Add rollout telemetry assertions**

Assert that explicit contracts are marked `contract_source="explicit"`, valid legacy prompts are marked `contract_source="legacy_text"`, and ambiguous legacy prompts return `QUERY_CONTRACT_AMBIGUOUS` before a worker process is created.

- [ ] **Step 4: Run the complete relevant suite**

Run:

```powershell
pytest -q tests/test_query_contract_boundary.py tests/test_query_contract_brand_extractor.py tests/test_insight_theme_anchor.py tests/test_insight_realtime_keywords.py tests/test_insight_topic_filter.py tests/test_insight_evidence_guard.py tests/test_insight_contract_injection.py tests/test_insight_realtime_query.py tests/test_mcp_tool_registry_parity.py
```

Expected: PASS.

- [ ] **Step 5: Run the repository test command**

Run:

```powershell
python tests/run_tests.py
```

Expected: the repository test runner completes successfully; any pre-existing unrelated failure must be recorded with its test name and traceback.

- [ ] **Step 6: Commit rollout tests and documentation**

```powershell
git add tests/test_insight_theme_anchor.py tests/test_insight_realtime_keywords.py docs/structured-crawl-platform-fix-implementation-report.md
git commit -m "test: cover unseen topics and contract-driven Insight rollout"
```

## Self-review checklist

- The next unseen topic can be supplied through `query_contract.topic` without editing `_KNOWN_ENTITY_RULES`.
- Free-text callers no longer receive a silently truncated topic; ambiguous input stops with an actionable error.
- The same contract payload is used before search history creation and during final formatting.
- Legacy formatter payloads reconstruct a filter contract instead of bypassing filtering.
- Realtime SQL cannot accept a historical same-keyword row solely because its keyword matches.
- Publication date and crawl modification time are treated as separate constraints.
- Tests cover both explicit structured contracts and generic unseen free-text topics.
