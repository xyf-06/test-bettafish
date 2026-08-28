# Insight Complete Evidence Content Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Preserve platform titles and complete body text from Insight database queries through `QueryResult`, `search_history`, EvidenceGuard, and sentiment analysis without weakening fail-closed evidence validation.

**Architecture:** Add backward-compatible `title` and `content` fields to `QueryResult` and centralize trusted table-to-text extraction in `MediaCrawlerDB`. Route every Insight query result through that extraction contract, then use one Agent serializer for both initial and reflection searches. Existing `Search` JSON fields and EvidenceGuard remain unchanged.

**Tech Stack:** Python 3, dataclasses, MySQL/PostgreSQL-compatible query construction already used by the repository, pytest, unittest mocks.

---

## File Structure

- Modify `InsightEngine/tools/search.py`: define the structured text contract and populate it in all six database query paths.
- Modify `InsightEngine/agent.py`: serialize structured query results once for initial/reflection summaries and prefer body text for sentiment analysis.
- Create `tests/test_insight_evidence_content_contract.py`: focused contract, non-realtime query, hot/comment query, Agent mapping, state round-trip, and sentiment tests.
- Modify `tests/test_search_history_provenance.py`: strengthen realtime parent/comment assertions for separate title and body fields.
- Modify `tests/test_insight_topic_filter.py`: prove body-only topic matches survive filtering.
- Do not modify `InsightEngine/state/state.py`, `InsightEngine/utils/evidence_guard.py`, database schemas, MCP schemas, or any `QueryEngine/` file.

### Task 1: Add the Backward-Compatible QueryResult Text Contract

**Files:**
- Modify: `InsightEngine/tools/search.py:32-55,180-211`
- Create: `tests/test_insight_evidence_content_contract.py`

- [ ] **Step 1: Write failing compatibility and extraction tests**

Create `tests/test_insight_evidence_content_contract.py` with:

```python
from types import SimpleNamespace

import pytest

from InsightEngine.agent import DeepSearchAgent
from InsightEngine.state.state import Research
from InsightEngine.tools.search import DBResponse, MediaCrawlerDB, QueryResult


def test_query_result_legacy_constructor_defaults_structured_text_fields():
    result = QueryResult("zhihu", "content", "兼容展示文本", "旧作者")

    assert result.title == ""
    assert result.content == ""
    assert result.title_or_content == "兼容展示文本"
    assert result.author_nickname == "旧作者"


def test_table_text_extraction_keeps_title_and_all_unique_body_fields():
    title, content, display = MediaCrawlerDB._extract_table_text(
        {
            "title": "瑞幸七夕新品",
            "desc": "饮品口味与包装介绍",
            "content_text": "消费者反馈正文",
            "source_keyword": "瑞幸 新品 反馈",
        },
        "zhihu_content",
    )

    assert title == "瑞幸七夕新品"
    assert content == "饮品口味与包装介绍\n消费者反馈正文"
    assert display == "瑞幸七夕新品"
    assert "source_keyword" not in content
    assert "瑞幸 新品 反馈" not in content


def test_table_text_extraction_deduplicates_body_and_falls_back_to_title():
    title, content, display = MediaCrawlerDB._extract_table_text(
        {"title": "只有标题", "desc": "", "content_text": None},
        "zhihu_content",
    )

    assert (title, content, display) == ("只有标题", "只有标题", "只有标题")

    _, xhs_content, _ = MediaCrawlerDB._extract_table_text(
        {"title": "联名新品", "desc": "同一正文", "tag_list": "同一正文"},
        "xhs_note",
    )
    assert xhs_content == "同一正文"
```

- [ ] **Step 2: Run the new tests and verify RED**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py -v
```

Expected: collection or assertion failures because `QueryResult.title`,
`QueryResult.content`, and `MediaCrawlerDB._extract_table_text` do not exist.

- [ ] **Step 3: Implement the minimal structured text contract**

In `InsightEngine/tools/search.py`, add `Tuple` to the typing import and define
trusted mappings near `REALTIME_TABLES`:

```python
from typing import List, Dict, Any, Optional, Sequence, Tuple


TABLE_TEXT_FIELDS: Dict[str, Tuple[Optional[str], Tuple[str, ...]]] = {
    "bilibili_video": ("title", ("desc",)),
    "douyin_aweme": ("title", ("desc",)),
    "kuaishou_video": ("title", ("desc",)),
    "xhs_note": ("title", ("desc", "tag_list")),
    "zhihu_content": ("title", ("desc", "content_text")),
    "tieba_note": ("title", ("desc",)),
    "weibo_note": (None, ("content",)),
    "daily_news": ("title", ()),
    "bilibili_video_comment": (None, ("content",)),
    "douyin_aweme_comment": (None, ("content",)),
    "kuaishou_video_comment": (None, ("content",)),
    "weibo_note_comment": (None, ("content",)),
    "xhs_note_comment": (None, ("content",)),
    "zhihu_comment": (None, ("content",)),
    "tieba_comment": (None, ("content",)),
}
```

Append `title` and `content` after the existing optional fields. Appending rather
than inserting preserves legacy positional argument binding as well as keyword
construction:

```python
@dataclass
class QueryResult:
    platform: str
    content_type: str
    title_or_content: str
    author_nickname: Optional[str] = None
    url: Optional[str] = None
    publish_time: Optional[datetime] = None
    engagement: Dict[str, int] = field(default_factory=dict)
    source_keyword: Optional[str] = None
    hotness_score: float = 0.0
    source_table: str = ""
    title: str = ""
    content: str = ""
```

Add the extraction methods to `MediaCrawlerDB` after `_extract_engagement`:

```python
    @staticmethod
    def _clean_text(value: Any) -> str:
        return "" if value is None else str(value).strip()

    @classmethod
    def _extract_text_fields(
        cls,
        row: Dict[str, Any],
        title_field: Optional[str],
        content_fields: Sequence[str],
    ) -> Tuple[str, str, str]:
        title = cls._clean_text(row.get(title_field)) if title_field else ""
        body_parts: List[str] = []
        seen = set()
        for field_name in content_fields:
            value = cls._clean_text(row.get(field_name))
            if not value or value in seen:
                continue
            seen.add(value)
            body_parts.append(value)
        content = "\n".join(body_parts) or title
        return title, content, title or content

    @classmethod
    def _extract_table_text(
        cls,
        row: Dict[str, Any],
        table: str,
    ) -> Tuple[str, str, str]:
        title_field, content_fields = TABLE_TEXT_FIELDS.get(
            table,
            (None, ("content",)),
        )
        return cls._extract_text_fields(row, title_field, content_fields)
```

- [ ] **Step 4: Run focused tests and verify GREEN**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py -v
```

Expected: `3 passed`.

- [ ] **Step 5: Commit the contract**

```powershell
git add -- InsightEngine/tools/search.py tests/test_insight_evidence_content_contract.py
git commit -m "feat(insight): add structured query result text"
```

### Task 2: Populate Structured Text in Non-Realtime Searches

**Files:**
- Modify: `InsightEngine/tools/search.py:277-402,744-813`
- Modify: `tests/test_insight_evidence_content_contract.py`

- [ ] **Step 1: Add failing global/date/platform query tests**

Append to `tests/test_insight_evidence_content_contract.py`:

```python
def _db_with_zhihu_row():
    row = {
        "id": 1,
        "title": "瑞幸七夕新品标题",
        "desc": "新品描述",
        "content_text": "消费者评价正文",
        "source_keyword": "瑞幸 新品",
        "content_url": "https://www.zhihu.com/question/1/answer/2",
        "created_time": 1787500000,
        "user_nickname": "用户甲",
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: set(row) if table == "zhihu_content" else set()
    captured = []

    def execute(query, params=None):
        captured.append((query, params))
        if "FROM `zhihu_content`" in query or 'FROM "zhihu_content"' in query:
            return [row]
        return []

    db._execute_query = execute
    return db, captured


@pytest.mark.parametrize(
    ("method_name", "kwargs"),
    [
        ("search_topic_globally", {"topic": "瑞幸", "limit_per_table": 2}),
        (
            "search_topic_by_date",
            {
                "topic": "瑞幸",
                "start_date": "2026-08-01",
                "end_date": "2026-08-24",
                "limit_per_table": 2,
            },
        ),
        (
            "search_topic_on_platform",
            {"platform": "zhihu", "topic": "瑞幸", "limit": 2},
        ),
    ],
)
def test_non_realtime_searches_preserve_title_and_complete_body(method_name, kwargs):
    db, _ = _db_with_zhihu_row()

    response = getattr(db, method_name)(**kwargs)
    result = next(item for item in response.results if item.source_table == "zhihu_content")

    assert result.title == "瑞幸七夕新品标题"
    assert result.content == "新品描述\n消费者评价正文"
    assert result.title_or_content == "瑞幸七夕新品标题"
    assert "瑞幸 新品" not in result.content


def test_global_search_omits_missing_optional_topic_columns():
    db, captured = _db_with_zhihu_row()
    db._get_table_columns = lambda table: (
        {"id", "title", "content_text", "source_keyword"}
        if table == "zhihu_content"
        else set()
    )

    db.search_topic_globally("瑞幸", limit_per_table=2)

    query = next(sql for sql, _ in captured if "zhihu_content" in sql)
    assert "`content_text` LIKE" in query or '"content_text" LIKE' in query
    assert "`desc` LIKE" not in query
    assert '"desc" LIKE' not in query
```

- [ ] **Step 2: Run the non-realtime tests and verify RED**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py -k "non_realtime or optional_topic" -v
```

Expected: failures showing empty `title`/`content`, plus a query containing the
missing `desc` field.

- [ ] **Step 3: Filter search fields through trusted schema inspection**

Add this helper after `_extract_table_text` in `MediaCrawlerDB`:

```python
    def _available_search_fields(
        self,
        table: str,
        candidates: Sequence[str],
    ) -> List[str]:
        columns = set(self._get_table_columns(table))
        if not columns:
            return list(candidates)
        return [field_name for field_name in candidates if field_name in columns]
```

In `search_topic_globally`, `search_topic_by_date`, and
`search_topic_on_platform`, replace direct iteration over `config["fields"]`
with:

```python
            search_fields = self._available_search_fields(table, config["fields"])
            if not search_fields:
                logger.warning(f"Search skipped {table}: no configured topic fields are available")
                continue
```

Build each topic clause and parameter list from `search_fields`, never from the
unfiltered candidate list.

- [ ] **Step 4: Populate all three non-realtime QueryResult constructors**

Immediately before each constructor in the three methods, extract structured
text:

```python
                title, body, display_text = self._extract_table_text(row, table)
```

Use these values in every constructor:

```python
                all_results.append(QueryResult(
                    platform=table.split("_")[0],
                    content_type=config["type"],
                    title_or_content=display_text,
                    title=title,
                    content=body,
                    author_nickname=(
                        row.get("nickname")
                        or row.get("user_nickname")
                        or row.get("user_name")
                    ),
                    url=(
                        row.get("video_url")
                        or row.get("note_url")
                        or row.get("content_url")
                        or row.get("url")
                        or row.get("aweme_url")
                    ),
                    publish_time=self._to_datetime(time_key),
                    engagement=self._extract_engagement(row),
                    source_keyword=row.get("source_keyword"),
                    source_table=table,
                ))
```

For `search_topic_on_platform`, use its explicit platform value:

```python
                all_results.append(QueryResult(
                    platform=platform,
                    content_type=config["type"],
                    title_or_content=display_text,
                    author_nickname=(
                        row.get("nickname")
                        or row.get("user_nickname")
                        or row.get("user_name")
                    ),
                    url=(
                        row.get("video_url")
                        or row.get("note_url")
                        or row.get("content_url")
                        or row.get("url")
                        or row.get("aweme_url")
                    ),
                    publish_time=self._to_datetime(time_key),
                    engagement=self._extract_engagement(row),
                    source_keyword=row.get("source_keyword"),
                    source_table=table,
                    title=title,
                    content=body,
                ))
```

- [ ] **Step 5: Run focused and existing date-unit tests**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py tests/test_insight_douyin_time_units.py -v
```

Expected: all tests pass, including the existing Douyin seconds contract.

- [ ] **Step 6: Commit non-realtime query propagation**

```powershell
git add -- InsightEngine/tools/search.py tests/test_insight_evidence_content_contract.py
git commit -m "fix(insight): preserve bodies in database searches"
```

### Task 3: Cover Hot, Realtime, and Comment Query Paths

**Files:**
- Modify: `InsightEngine/tools/search.py:213-269,425-705,707-742`
- Modify: `tests/test_insight_evidence_content_contract.py`
- Modify: `tests/test_search_history_provenance.py:70-98`

- [ ] **Step 1: Add failing hot and comment contract tests**

Append to `tests/test_insight_evidence_content_contract.py`:

```python
def test_hot_content_projects_and_preserves_title_and_body_columns():
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: set()
    captured = {}

    def execute(query, params=None):
        captured["query"] = query
        return [{
            "p": "xhs",
            "t": "note",
            "title": "瑞幸联名新品",
            "content_primary": "用户评价正文",
            "content_secondary": "七夕 联名",
            "author": "用户乙",
            "url": "https://www.xiaohongshu.com/explore/1",
            "ts": 1787500000000,
            "hotness_score": 12.0,
            "source_keyword": "瑞幸 新品",
            "tbl": "xhs_note",
        }]

    db._execute_query = execute
    response = db.search_hot_content(limit=1)
    result = response.results[0]

    assert "content_primary" in captured["query"]
    assert "content_secondary" in captured["query"]
    assert result.title == "瑞幸联名新品"
    assert result.content == "用户评价正文\n七夕 联名"
    assert result.title_or_content == "瑞幸联名新品"


def test_comment_search_stores_comment_as_body_without_fake_title():
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: {
        "content", "nickname", "create_time", "like_count"
    }
    db._execute_query = lambda query, params=None: [{
        "platform": "weibo",
        "content": "这次联名口味清爽",
        "author": "用户丙",
        "ts": "2026-08-20 12:00:00",
        "likes": "3",
        "source_table": "weibo_note_comment",
    }]

    result = db.get_comments_for_topic("瑞幸", limit=1).results[0]

    assert result.title == ""
    assert result.content == "这次联名口味清爽"
    assert result.title_or_content == "这次联名口味清爽"
```

In `tests/test_search_history_provenance.py`, replace the final realtime
assertions with separate-field expectations:

```python
    parent = next(item for item in response.results if item.content_type == "content")
    assert parent.title == "小米汽车体验"
    assert parent.content == "车主正文中的具体体验"
    assert parent.title_or_content == "小米汽车体验"
    assert parent.publish_time is not None
```

Add a realtime comment assertion test to the same file:

```python
def test_realtime_comment_keeps_body_without_manufacturing_title():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
        "weibo_note_comment": {
            "note_id", "content", "create_date_time", "last_modify_ts",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())

    def execute(query, params=None):
        if "FROM `weibo_note`" in query:
            return [{
                "id": 1,
                "note_id": "note-1",
                "content": "瑞幸发布七夕联名",
                "note_url": "https://weibo.com/1",
                "create_date_time": "2026-08-20 10:00:00",
                "last_modify_ts": 1787191200000,
                "source_keyword": "瑞幸",
            }]
        if "FROM `weibo_note_comment`" in query:
            return [{
                "id": 2,
                "note_id": "note-1",
                "content": "包装好看，甜度偏高",
                "create_date_time": "2026-08-20 10:10:00",
                "last_modify_ts": 1787191800000,
            }]
        return []

    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="瑞幸",
        crawl_started_at="2026-08-20T09:59:00",
        crawl_finished_at="2026-08-20T10:20:00",
        crawl_keywords=["瑞幸"],
        platforms=["wb"],
    )

    comment = next(item for item in response.results if item.content_type == "comment")
    assert comment.title == ""
    assert comment.content == "包装好看，甜度偏高"
    assert comment.title_or_content == "包装好看，甜度偏高"
```

- [ ] **Step 2: Run hot/realtime/comment tests and verify RED**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py tests/test_search_history_provenance.py -v
```

Expected: hot SQL lacks body aliases and realtime/comment results lack separate
`title`/`content` values.

- [ ] **Step 3: Project normalized text columns in `search_hot_content`**

Define trusted hot-content projections inside `search_hot_content`:

```python
        hot_text_fields = {
            "bilibili_video": ("title", "desc", None),
            "douyin_aweme": ("title", "desc", None),
            "weibo_note": (None, "content", None),
            "xhs_note": ("title", "desc", "tag_list"),
            "kuaishou_video": ("title", "desc", None),
            "zhihu_content": ("title", "desc", "content_text"),
        }
```

Change every UNION branch to project identical aliases:

```python
        query_template = (
            "SELECT '{platform}' AS p, '{type}' AS t, "
            "{title} AS title, {content_primary} AS content_primary, "
            "{content_secondary} AS content_secondary, {author} AS author, "
            "{url} AS url, {ts} AS ts, {formula} AS hotness_score, "
            "{source_keyword} AS source_keyword, '{tbl}' AS tbl "
            "FROM `{tbl}` WHERE {time_filter}"
        )
```

For each table, fill the three normalized projection expressions before
formatting the query:

```python
            columns = set(self._get_table_columns(table))

            def text_projection(field_name: Optional[str]) -> str:
                if field_name is None:
                    return "NULL"
                if columns and field_name not in columns:
                    return "NULL"
                return f"`{field_name}`"

            title_field, primary_field, secondary_field = hot_text_fields[table]
            field_subs.update({
                "title": text_projection(title_field),
                "content_primary": text_projection(primary_field),
                "content_secondary": text_projection(secondary_field),
                "source_keyword": text_projection("source_keyword"),
            })
```

Convert returned rows with:

```python
        formatted_results = []
        for row in raw_results:
            title, body, display_text = self._extract_text_fields(
                row,
                "title",
                ("content_primary", "content_secondary"),
            )
            formatted_results.append(QueryResult(
                platform=row["p"],
                content_type=row["t"],
                title_or_content=display_text,
                title=title,
                content=body,
                author_nickname=row.get("author"),
                url=row.get("url"),
                publish_time=self._to_datetime(row.get("ts")),
                engagement=self._extract_engagement(row),
                hotness_score=row.get("hotness_score", 0.0),
                source_keyword=row.get("source_keyword"),
                source_table=row["tbl"],
            ))
```

- [ ] **Step 4: Populate realtime parents, realtime comments, and comment search**

Replace realtime parent title/body assembly with:

```python
                title, body, display_text = self._extract_table_text(row, parent_table)
```

Then set `title_or_content=display_text`, `title=title`, and `content=body` in
the parent constructor.

For realtime comments and `get_comments_for_topic`, use the comment text as the
body without creating a fake title:

```python
                comment_body = self._clean_text(row.get("content"))
                results.append(QueryResult(
                    platform=config["result_platform"],
                    content_type="comment",
                    title_or_content=comment_body,
                    title="",
                    content=comment_body,
                    author_nickname=(
                        row.get("nickname")
                        or row.get("user_nickname")
                        or row.get("user_name")
                    ),
                    url=parent.get(config["url"]) or parent.get("url"),
                    publish_time=self._to_datetime(row.get(config["comment_publish"])),
                    engagement=self._extract_engagement(row),
                    source_keyword=parent.get("source_keyword") or topic,
                    source_table=comment_table,
                ))
```

Replace the `get_comments_for_topic` list comprehension with this explicit
conversion:

```python
        formatted = []
        for row in raw_results:
            comment_body = self._clean_text(row.get("content"))
            formatted.append(QueryResult(
                platform=row["platform"],
                content_type="comment",
                title_or_content=comment_body,
                author_nickname=row.get("author"),
                publish_time=self._to_datetime(row.get("ts")),
                engagement={
                    "likes": int(row["likes"])
                    if str(row.get("likes", "")).isdigit()
                    else 0
                },
                source_table=row["source_table"],
                title="",
                content=comment_body,
            ))
```

- [ ] **Step 5: Run all query-path tests**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py tests/test_search_history_provenance.py tests/test_insight_realtime_query.py -v
```

Expected: all tests pass; realtime provenance and date-window behavior remain
unchanged.

- [ ] **Step 6: Commit complete query-path coverage**

```powershell
git add -- InsightEngine/tools/search.py tests/test_insight_evidence_content_contract.py tests/test_search_history_provenance.py
git commit -m "fix(insight): propagate complete evidence from every query"
```

### Task 4: Use the Contract in Initial Summary, Reflection, Filtering, and Sentiment

**Files:**
- Modify: `InsightEngine/agent.py:482-518,977-1134,1142-1303`
- Modify: `tests/test_insight_evidence_content_contract.py`
- Modify: `tests/test_insight_topic_filter.py`

- [ ] **Step 1: Add failing Agent, state, and sentiment tests**

Append to `tests/test_insight_evidence_content_contract.py`:

```python
class RecordingSummaryNode:
    def __init__(self):
        self.calls = []

    def mutate_state(self, input_data, state, paragraph_index, **kwargs):
        self.calls.append(input_data)
        state.paragraphs[paragraph_index].research.latest_summary = (
            "用户评价正文提到甜度偏高。[S1]"
        )
        return state


class FixedSearchNode:
    def run(self, input_data, **kwargs):
        return {
            "search_query": "瑞幸 新品",
            "search_tool": "search_topic_globally",
            "reasoning": "围绕主题补充证据",
        }


def _agent_for_summary_mapping():
    agent = object.__new__(DeepSearchAgent)
    agent.state = State(query="瑞幸新品反馈")
    agent.state.add_paragraph("新品反馈", "分析用户原始反馈")
    agent.config = SimpleNamespace(
        MAX_REFLECTIONS=1,
        DEFAULT_SEARCH_TOPIC_GLOBALLY_LIMIT_PER_TABLE=2,
        DEFAULT_SEARCH_TOPIC_BY_DATE_LIMIT_PER_TABLE=2,
        DEFAULT_GET_COMMENTS_FOR_TOPIC_LIMIT=2,
        DEFAULT_SEARCH_TOPIC_ON_PLATFORM_LIMIT=2,
        DEFAULT_SEARCH_HOT_CONTENT_LIMIT=2,
        MAX_SEARCH_RESULTS_FOR_LLM=0,
        MAX_CONTENT_LENGTH=1000,
    )
    agent.first_search_node = FixedSearchNode()
    agent.reflection_node = FixedSearchNode()
    agent.first_summary_node = RecordingSummaryNode()
    agent.reflection_summary_node = RecordingSummaryNode()
    result = QueryResult(
        platform="xhs",
        content_type="note",
        title_or_content="瑞幸七夕新品",
        title="瑞幸七夕新品",
        content="用户评价正文提到甜度偏高",
        source_keyword="瑞幸 新品",
        source_table="xhs_note",
    )
    agent.execute_search_tool = lambda *args, **kwargs: DBResponse(
        tool_name="search_topic_globally",
        parameters={},
        results=[result],
        results_count=1,
    )
    return agent


def test_initial_and_reflection_summaries_receive_complete_body():
    agent = _agent_for_summary_mapping()

    agent._initial_search_and_summary(0)
    agent._reflection_loop(0)

    first_evidence = agent.first_summary_node.calls[0]["evidence_sources"][0]
    reflection_evidence = agent.reflection_summary_node.calls[0]["evidence_sources"][0]
    assert first_evidence["title"] == "瑞幸七夕新品"
    assert first_evidence["content"] == "用户评价正文提到甜度偏高"
    assert "raw_content" not in first_evidence
    assert reflection_evidence["content"] == "用户评价正文提到甜度偏高"


def test_search_state_json_round_trip_keeps_complete_body():
    research = Research()
    research.add_search_results(
        "瑞幸",
        [{"title": "联名新品", "content": "完整消费者评价正文"}],
    )

    restored = Research.from_dict(research.to_dict())

    assert restored.search_history[0].title == "联名新品"
    assert restored.search_history[0].content == "完整消费者评价正文"


def test_sentiment_analysis_prefers_complete_body_over_display_text():
    captured = {}

    class SentimentAnalyzer:
        is_initialized = True
        is_disabled = False

        def analyze_query_results(self, query_results, text_field, min_confidence):
            captured["query_results"] = query_results
            captured["text_field"] = text_field
            return {"sentiment_analysis": {"total_analyzed": 1}}

    agent = object.__new__(DeepSearchAgent)
    agent.sentiment_analyzer = SentimentAnalyzer()
    result = QueryResult(
        platform="xhs",
        content_type="note",
        title_or_content="联名新品",
        title="联名新品",
        content="用户评价正文称甜度偏高",
    )

    analysis = agent._perform_sentiment_analysis([result])

    assert analysis == {"total_analyzed": 1}
    assert captured["text_field"] == "content"
    assert captured["query_results"][0]["content"] == "用户评价正文称甜度偏高"
```

At the top of the test file, import `State` with `Research`:

```python
from InsightEngine.state.state import Research, State
```

Append this test to `tests/test_insight_topic_filter.py`:

```python
    def test_topic_filter_uses_structured_body_when_display_text_lacks_topic(self):
        result = QueryResult(
            platform="xhs",
            content_type="note",
            title_or_content="七夕饮品体验",
            title="七夕饮品体验",
            content="瑞幸新品甜度偏高，但包装受到好评",
        )

        filtered = filter_topic_relevant_results([result], "瑞幸")

        self.assertEqual(filtered, [result])
```

- [ ] **Step 2: Run Agent and filter tests and verify RED**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py tests/test_insight_topic_filter.py -v
```

Expected: initial/reflection evidence still copies `title_or_content`, includes
`raw_content`, and sentiment analysis receives the display text.

- [ ] **Step 3: Add one Agent evidence serializer**

Add this method near `_perform_sentiment_analysis` in `InsightEngine/agent.py`:

```python
    @staticmethod
    def _search_result_to_evidence(result, search_query: str) -> Dict[str, Any]:
        display_text = result.title_or_content or ""
        return {
            "title": result.title or display_text,
            "url": result.url or "",
            "content": result.content or display_text,
            "score": result.hotness_score,
            "published_date": (
                result.publish_time.isoformat() if result.publish_time else None
            ),
            "platform": result.platform,
            "source_table": result.source_table,
            "source_keyword": result.source_keyword or search_query,
            "content_type": result.content_type,
            "author": result.author_nickname,
            "engagement": result.engagement,
        }
```

In both `_initial_search_and_summary` and `_reflection_loop`, replace their
duplicated dictionaries with:

```python
                    search_results.append(
                        self._search_result_to_evidence(result, search_query)
                    )
```

This intentionally removes transient `raw_content`; `content` is the single
body field consumed by state serialization and EvidenceGuard.

- [ ] **Step 4: Make sentiment analysis prefer body text**

Change `_perform_sentiment_analysis` result mapping to:

```python
                result_dict = {
                    "content": result.content or result.title_or_content,
                    "platform": result.platform,
                    "author": result.author_nickname,
                    "url": result.url,
                    "publish_time": (
                        str(result.publish_time) if result.publish_time else None
                    ),
                }
```

Do not change `InsightEngine/utils/topic_filter.py`; it already reads
`title_or_content`, `title`, and `content` for object results.

- [ ] **Step 5: Run focused Agent, state, filtering, and EvidenceGuard tests**

Run:

```powershell
pytest tests/test_insight_evidence_content_contract.py tests/test_insight_topic_filter.py tests/test_insight_evidence_guard.py -v
```

Expected: all tests pass. In particular, existing EvidenceGuard tests must still
reject missing evidence, missing citations, nonexistent source IDs, unsupported
claims, and unsupported numbers.

- [ ] **Step 6: Commit Agent propagation without guard changes**

```powershell
git add -- InsightEngine/agent.py tests/test_insight_evidence_content_contract.py tests/test_insight_topic_filter.py
git commit -m "fix(insight): use complete evidence in summaries"
```

### Task 5: Verify Scope, Compatibility, and Fail-Closed Behavior

**Files:**
- Verify only; no production file changes expected.

- [ ] **Step 1: Run the complete targeted regression group**

```powershell
pytest tests/test_insight_evidence_content_contract.py tests/test_search_history_provenance.py tests/test_insight_topic_filter.py tests/test_insight_realtime_query.py tests/test_insight_douyin_time_units.py tests/test_insight_evidence_guard.py -v
```

Expected: every selected test passes.

- [ ] **Step 2: Run the full repository test suite**

```powershell
pytest -q
```

Expected: exit code `0` with no failures or errors.

- [ ] **Step 3: Check formatting and prohibited scope**

```powershell
git diff --check 7e024ed..HEAD
git diff --name-only 7e024ed..HEAD
```

Expected: no whitespace errors. Implementation changes are limited to:

```text
InsightEngine/agent.py
InsightEngine/tools/search.py
tests/test_insight_evidence_content_contract.py
tests/test_insight_topic_filter.py
tests/test_search_history_provenance.py
```

The diff must not contain `InsightEngine/utils/evidence_guard.py`,
`InsightEngine/state/state.py`, database schema files, MCP files, or
`QueryEngine/` files.

- [ ] **Step 4: Inspect the final commits**

```powershell
git log --oneline 7e024ed..HEAD
```

Expected: four focused implementation commits corresponding to Tasks 1-4; no
push, merge, branch cleanup, or unrelated working-tree content.
