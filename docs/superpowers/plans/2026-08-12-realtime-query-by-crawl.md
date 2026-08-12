# Realtime Query By Crawl Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make realtime Insight searches select records created or updated by the current MindSpider run, then include comments linked to those matched parent records without restricting by public publication date.

**Architecture:** Add a dedicated `MediaCrawlerDB.search_topic_realtime` query path. It receives the immutable topic anchor plus MindSpider run metadata, selects platform-specific parent rows using `last_modify_ts` or `source_keyword`, and then selects comments by parent IDs and the same crawl window. `DeepSearchAgent` dispatches both initial and reflection searches to this path only when realtime prefetch metadata is present; ordinary global/date searches remain unchanged.

**Tech Stack:** Python 3.11+, SQLAlchemy async database helper, `unittest`/`pytest`, existing `DBResponse`, `QueryResult`, `QueryContract`, and `State.realtime_prefetch`.

---

### Task 1: Add failing realtime database-query tests

**Files:**
- Create: `tests/test_insight_realtime_query.py`
- Reference: `InsightEngine/tools/search.py:38-52` for `QueryResult`/`DBResponse` and `InsightEngine/tools/search.py:135-140` for schema introspection.

- [ ] **Step 1: Write tests for crawl-window selection and source-keyword fallback**

```python
from datetime import datetime
from unittest.mock import patch

from InsightEngine.tools.search import MediaCrawlerDB


def _parent_row(table, parent_id, published_at, modified_ts, source_keyword="麦当劳新品"):
    return {
        "id": parent_id,
        "video_id": parent_id,
        "aweme_id": parent_id,
        "note_id": parent_id,
        "content_id": parent_id,
        "content": "麦当劳新品口味反馈",
        "title": "麦当劳新品口味反馈",
        "desc": "用户评价",
        "content_text": "用户评价",
        "source_keyword": source_keyword,
        "last_modify_ts": modified_ts,
        "create_date_time": published_at,
        "create_time": 1,
        "time": 1,
        "created_time": "1",
        "note_url": "https://example.test/parent",
        "content_url": "https://example.test/parent",
        "video_url": "https://example.test/parent",
        "aweme_url": "https://example.test/parent",
    }


def test_realtime_query_returns_old_publication_date_when_updated_this_run():
    db = MediaCrawlerDB()
    captured = []
    parent = _parent_row(
        "weibo_note", 10, "2024-01-01 00:00:00", 1_754_000_100,
    )

    def fake_execute(sql, params=None):
        captured.append((sql, params))
        if "weibo_note_comment" in sql:
            return []
        return [parent]

    with patch.object(db, "_get_table_columns", return_value=[
        "id", "content", "source_keyword", "last_modify_ts", "create_date_time",
        "note_id", "note_url", "nickname",
    ]), patch.object(db, "_execute_query", side_effect=fake_execute):
        response = db.search_topic_realtime(
            topic="麦当劳",
            crawl_started_at="2025-08-01T00:00:00",
            crawl_finished_at="2025-08-01T00:10:00",
            crawl_keywords=["麦当劳新品"],
            platforms=["wb"],
            limit_per_table=20,
        )

    assert response.results_count == 1
    assert response.results[0].source_table == "weibo_note"
    assert captured


def test_realtime_query_includes_comment_without_topic_text_only_when_parent_matches():
    db = MediaCrawlerDB()
    parent = _parent_row("bilibili_video", 11, "2023-01-01 00:00:00", 1_754_000_100)
    comment = {
        "id": 20,
        "content": "真的比上次好吃",
        "last_modify_ts": 1_754_000_101,
        "video_id": 11,
        "nickname": "viewer",
    }

    def fake_execute(sql, params=None):
        if "bilibili_video_comment" in sql:
            return [comment]
        return [parent]

    with patch.object(db, "_get_table_columns", return_value=[
        "id", "title", "desc", "source_keyword", "last_modify_ts", "video_id",
        "video_url", "create_time",
    ]), patch.object(db, "_execute_query", side_effect=fake_execute):
        response = db.search_topic_realtime(
            topic="麦当劳",
            crawl_started_at="2025-08-01T00:00:00",
            crawl_finished_at="2025-08-01T00:10:00",
            crawl_keywords=["麦当劳新品"],
            platforms=["bili"],
            limit_per_table=20,
        )

    assert [result.content_type for result in response.results] == ["video", "comment"]
    assert response.results[1].source_keyword == "麦当劳新品"
    assert response.results[1].url == "https://example.test/parent"


def test_realtime_query_rejects_orphan_comments_and_unknown_platforms():
    db = MediaCrawlerDB()
    with patch.object(db, "_execute_query") as execute:
        response = db.search_topic_realtime(
            topic="麦当劳",
            crawl_started_at="2025-08-01T00:00:00",
            crawl_finished_at="2025-08-01T00:10:00",
            crawl_keywords=["麦当劳新品"],
            platforms=["unknown"],
            limit_per_table=20,
        )

    assert response.results == []
    execute.assert_not_called()
```

- [ ] **Step 2: Run the focused tests and verify the expected RED state**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_query.py -q
```

Expected: FAIL with `AttributeError: 'MediaCrawlerDB' object has no attribute 'search_topic_realtime'`.

### Task 2: Implement the platform-aware realtime query

**Files:**
- Modify: `InsightEngine/tools/search.py` after `search_topic_by_date`.
- Test: `tests/test_insight_realtime_query.py`.

- [ ] **Step 1: Add explicit content/comment table mappings**

Define a module-level mapping containing `platform`, parent table, comment table, parent ID, comment parent ID, content fields, URL field, and publish timestamp field for `wb`, `zhihu`, `bili`, `xhs`, `dy`, plus existing `kuaishou` and `tieba` compatibility. Do not infer table names from user input.

- [ ] **Step 2: Add strict timestamp and keyword normalization helpers**

Implement `_parse_realtime_timestamp(value)` returning Unix seconds or `None`; accept ISO strings with timezone offsets and naive ISO strings, reject malformed values. Normalize keywords with stripped, non-empty strings and cap them at the configured query limit.

- [ ] **Step 3: Implement `search_topic_realtime` with parent-first selection**

Use this method signature:

```python
def search_topic_realtime(
    self,
    topic: str,
    crawl_started_at: str,
    crawl_finished_at: str,
    crawl_keywords: Sequence[str],
    platforms: Sequence[str],
    limit_per_table: int = 100,
) -> DBResponse:
```

For every whitelisted platform, inspect columns using `_get_table_columns`. Skip a table when `last_modify_ts` and `source_keyword` are both absent. Build parameterized SQL with:

```sql
(
    (`last_modify_ts` >= :window_start AND `last_modify_ts` <= :window_end)
    OR `source_keyword` IN (:keyword_0, :keyword_1, ...)
)
AND <existing topic-field LIKE clause>
ORDER BY `last_modify_ts` DESC, `id` DESC
LIMIT :limit
```

When a row is accepted only by `source_keyword`, keep the same topic-field predicate unless the keyword is an exact normalized crawl keyword; this prevents arbitrary old rows from bypassing topic filtering. Convert rows to `QueryResult` with `source_table`, `source_keyword`, publication time, and parent ID stored in an internal local map.

- [ ] **Step 4: Query comments only for matched parent IDs**

For each parent table, issue a second parameterized query against its mapped comment table with `parent_id IN (...)` and the same `last_modify_ts` window. Convert each comment to `QueryResult(content_type="comment")`, copy the parent `source_keyword` and URL, and do not apply a comment-text topic `LIKE` predicate. If the comment table is missing or the query fails, log the platform-specific error and return parent rows.

- [ ] **Step 5: Run the focused tests and verify GREEN**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_query.py -q
```

Expected: all focused realtime-query tests pass.

- [ ] **Step 6: Commit the database-query change**

```powershell
git add InsightEngine/tools/search.py tests/test_insight_realtime_query.py
git commit -m "feat: query realtime crawl evidence with linked comments"
```

### Task 3: Route Insight initial and reflection searches through realtime context

**Files:**
- Create or modify: `tests/test_insight_realtime_dispatch.py`.
- Modify: `InsightEngine/agent.py:647-657, 759-765, 924-930, and execute_search_tool branch near 290`.

- [ ] **Step 1: Write failing dispatch tests**

```python
def test_realtime_context_contains_run_window_keywords_and_platforms():
    agent = object.__new__(DeepSearchAgent)
    agent.state = State(realtime_prefetch={
        "enabled": True,
        "started_at": "2025-08-01T00:00:00",
        "finished_at": "2025-08-01T00:10:00",
        "keywords": ["麦当劳新品"],
        "platforms": ["wb", "bili"],
    })

    assert agent._realtime_query_context() == {
        "crawl_started_at": "2025-08-01T00:00:00",
        "crawl_finished_at": "2025-08-01T00:10:00",
        "crawl_keywords": ["麦当劳新品"],
        "platforms": ["wb", "bili"],
    }


def test_execute_search_tool_calls_realtime_method_without_date_window():
    agent = object.__new__(DeepSearchAgent)
    agent.config = SimpleNamespace(
        DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE=20,
        DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE=20,
        MAX_ANCHORED_SEARCH_QUERIES=1,
        ENABLE_SENTIMENT_ANALYSIS=False,
    )
    agent.query_contract = QueryContract.from_query("麦当劳")
    agent.state = State(query="麦当劳")
    agent.search_agency = FakeSearchAgencyWithRealtimeResult()

    response = agent.execute_search_tool(
        "search_topic_realtime",
        "麦当劳新品",
        crawl_started_at="2025-08-01T00:00:00",
        crawl_finished_at="2025-08-01T00:10:00",
        crawl_keywords=["麦当劳新品"],
        platforms=["wb"],
    )

    assert response.results_count == 1
    assert agent.search_agency.realtime_calls[0]["start_date"] is None
```

- [ ] **Step 2: Run dispatch tests and verify RED**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_dispatch.py -q
```

Expected: FAIL because `_realtime_query_context` and the `search_topic_realtime` dispatch branch do not exist.

- [ ] **Step 3: Add `_realtime_query_context` and preserve legacy `_fresh_date_range` behavior**

Return `None` unless `state.realtime_prefetch.enabled` is true and all four required values are valid. Keep `_fresh_date_range` for non-realtime/date-tool compatibility, but do not use it to select the realtime path.

- [ ] **Step 4: Route initial and reflection searches**

In `_initial_search_and_summary` and `_reflection_loop`, replace the realtime block that changes `search_topic_globally` to `search_topic_by_date` with:

```python
realtime_context = self._realtime_query_context()
if realtime_context and search_tool == "search_topic_globally":
    logger.info("  realtime prefetch enabled: using search_topic_realtime")
    search_tool = "search_topic_realtime"
    search_kwargs.update(realtime_context)
```

Do not set `realtime_fallback_global` or inject `start_date/end_date` in this branch.

- [ ] **Step 5: Add the execution branch**

In `execute_search_tool`, call `search_agency.search_topic_realtime(...)` using only the realtime context fields and the configured per-table limit. Preserve the existing optimized keyword plan, deduplication, topic filtering, platform balancing, and evidence metadata. Do not call `search_topic_globally` as a fallback when the realtime result is empty.

- [ ] **Step 6: Run focused dispatch tests and existing realtime tests**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_dispatch.py tests/test_insight_realtime_prefetch.py tests/test_insight_search_date_filters.py -q
```

Expected: all tests pass; existing explicit date-search tests continue to exercise `search_topic_by_date`.

- [ ] **Step 7: Commit the Insight routing change**

```powershell
git add InsightEngine/agent.py tests/test_insight_realtime_dispatch.py
git commit -m "feat: route realtime insight searches by crawl metadata"
```

### Task 4: Regression verification and evidence-safety checks

**Files:**
- Modify only if needed: `tests/test_insight_evidence_guard.py`, `tests/test_insight_theme_anchor.py`.

- [ ] **Step 1: Add the no-history-fallback regression test**

Configure a realtime agent whose fake realtime query returns no results, make `search_topic_globally` raise if called, run the paragraph search, and assert that no global fallback occurs and the existing `EvidenceGuardError` path is used before report saving.

- [ ] **Step 2: Run the complete relevant suite**

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_query.py tests/test_insight_realtime_dispatch.py tests/test_insight_realtime_prefetch.py tests/test_insight_search_date_filters.py tests/test_insight_evidence_guard.py tests/test_insight_theme_anchor.py -q
```

Expected: zero failures. Warnings from unrelated Pydantic/pytest-cache configuration may remain and must be reported separately.

- [ ] **Step 3: Inspect the final diff and repository status**

```powershell
git diff --check
git status --short
git log -3 --oneline
```

Confirm the diff contains only the realtime query implementation and its tests; preserve all unrelated existing user changes.

- [ ] **Step 4: Commit the regression tests if separate**

```powershell
git add tests/test_insight_evidence_guard.py tests/test_insight_theme_anchor.py
git commit -m "test: prevent realtime searches from using historical fallback"
```

## Plan Self-Review

- The design's time-window and `source_keyword` requirements are covered by Task 1 and Task 2.
- Parent/comment ID mappings and comment inheritance are covered by Task 1 and Task 2.
- Initial/reflection routing and preservation of non-realtime behavior are covered by Task 3.
- No-history fallback and evidence-first report behavior are covered by Task 4.
- No `TBD`, `TODO`, or unspecified implementation step remains.
- Method names and metadata keys are consistent across tasks: `search_topic_realtime`, `_realtime_query_context`, `crawl_started_at`, `crawl_finished_at`, `crawl_keywords`, and `platforms`.
