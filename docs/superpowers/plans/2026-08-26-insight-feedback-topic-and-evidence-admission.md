# Insight Feedback Topic and Evidence Admission Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Correct feedback-intent topic parsing and admit only body-grounded parent evidence or substantive comments bound to a body-verified parent, while preserving fail-closed EvidenceGuard behavior.

**Architecture:** Parse the research subject before generic suffix stripping, then carry strict subject aliases into realtime SQL and deterministic body filtering. Treat `source_keyword` only as crawl provenance, bind comments to parents verified in the same realtime query, propagate that binding through `QueryResult` and `Search`, and let EvidenceAdmission use verified parent inheritance without ever adding provenance text to evidence content. Expose count-only diagnostics at the SQL/filter/admission boundaries so an empty `search_history` can be traced without logging source bodies.

**Tech Stack:** Python 3.11, dataclasses, regular expressions, SQLAlchemy text queries, Loguru, pytest

---

## File Map

- Modify `InsightEngine/utils/query_contract.py`: parse audience-plus-feedback suffixes before generic suffixes and create strict iPhone numeric-model aliases.
- Modify `InsightEngine/utils/topic_filter.py`: separate body text from provenance, provide strict structured-subject matching, and return count diagnostics.
- Modify `InsightEngine/tools/search.py`: enforce `window AND crawl provenance AND body subject` in realtime SQL, validate returned parents, and attach trusted parent metadata to comments.
- Modify `InsightEngine/agent.py`: pass aliases to realtime search, preserve parent metadata in evidence dictionaries, and log count-only admission diagnostics.
- Modify `InsightEngine/state/state.py`: persist trusted parent metadata through `search_history` serialization.
- Modify `InsightEngine/utils/evidence_admission.py`: allow substantive comments to inherit subject and feedback semantics only from a verified parent binding.
- Modify `tests/test_query_contract_brand_extractor.py`: cover feedback suffix variants, ambiguity, and exact iPhone17 aliases.
- Modify `tests/test_insight_topic_filter.py`: cover keyword-only drops, provenance membership, alias matches, and numeric model boundaries.
- Modify `tests/test_insight_realtime_query.py`: inspect SQL shape, alias parameters, application-level parent validation, and diagnostic counts.
- Modify `tests/test_insight_source_identity.py`: verify comment-to-parent binding and reject mismatched parent IDs.
- Modify `tests/test_search_history_provenance.py`: verify parent metadata survives evidence and state conversion.
- Modify `tests/test_insight_evidence_admission.py`: cover verified-parent feedback inheritance and fail-closed negative cases.
- Modify `tests/test_insight_evidence_catalog_agent.py`: verify accepted/rejected admission counts and `search_history` behavior.

### Task 1: Parse Feedback Intent and Generate Strict Model Aliases

**Files:**
- Modify: `InsightEngine/utils/query_contract.py:340-566`
- Test: `tests/test_query_contract_brand_extractor.py`

- [ ] **Step 1: Write the failing feedback-intent and alias tests**

Add `pytest` and the ambiguous error import, then add these tests to `tests/test_query_contract_brand_extractor.py`:

```python
import pytest

from InsightEngine.utils.query_contract import (
    QueryContract,
    QueryContractAmbiguousError,
)


@pytest.mark.parametrize(
    ("query", "expected_topic", "expected_facet"),
    [
        ("分析iPhone17大众反馈情况", "iPhone17", "反馈"),
        ("分析iPhone17的大众反馈情况", "iPhone17", "反馈"),
        ("分析iPhone17用户评价", "iPhone17", "评价"),
        ("分析iPhone17的消费者口碑", "iPhone17", "口碑"),
        ("分析大众汽车用户反馈", "大众汽车", "反馈"),
    ],
)
def test_feedback_audience_suffix_is_removed_as_one_intent(
    query, expected_topic, expected_facet
):
    contract = QueryContract.from_query(query)

    assert contract.topic == expected_topic
    assert expected_facet in contract.facets


def test_feedback_audience_without_a_subject_fails_closed():
    with pytest.raises(QueryContractAmbiguousError):
        QueryContract.from_query("分析大众反馈情况")


def test_iphone_numeric_model_aliases_are_exact_and_narrow():
    contract = QueryContract.from_query("分析iPhone17的大众反馈情况")

    assert contract.topic == "iPhone17"
    assert contract.topic_aliases == (
        "iPhone 17",
        "iPhone-17",
        "苹果iPhone17",
        "苹果 iPhone 17",
    )
    forbidden = {"iPhone", "苹果手机", "iPhone16", "iPhone18", "iPhone17 Pro"}
    assert forbidden.isdisjoint(contract.topic_aliases)
```

- [ ] **Step 2: Run the target file and verify RED**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_query_contract_brand_extractor.py -q
```

Expected: FAIL because the current parser returns `iPhone17大众` or `iPhone17的大众`, does not raise on the subjectless form, and returns no numeric-model aliases.

- [ ] **Step 3: Implement longest-first feedback suffix parsing and strict aliases**

In `InsightEngine/utils/query_contract.py`, add `口碑` and `体验` to `_FACET_TERMS`, put the combined feedback-intent pattern before every shorter suffix, and add a deterministic numeric-model alias helper:

```python
_FACET_TERMS = (
    "购买体验",
    "新口味",
    "新品",
    "上新",
    "价格",
    "评价",
    "口碑",
    "体验",
    "反馈",
    "反映",
    "试吃",
    "试喝",
    "排队",
    "包装",
    "影响",
    "趋势",
    "风险",
    "预警",
    "停运",
    "暴雨",
    "大风",
)

_TOPIC_SUFFIX_PATTERNS = (
    r"最近新出产品的内容以及大众反馈情况$",
    r"最近新出产品的内容和大众反映情况$",
    r"新品内容以及大众反馈情况$",
    r"新品反馈和价格评价情况$",
    r"新品反馈情况$",
    r"新品反馈$",
    r"(?:的)?(?:大众|用户|消费者|公众|网民)?(?:反馈|反映|评价|口碑|体验)(?:情况)?$",
    r"舆情情况$",
    r"影响情况$",
    r"情况$",
    r"内容$",
    r"影响$",
    r"舆情$",
    r"分析$",
)

_IPHONE_NUMERIC_MODEL_RE = re.compile(
    r"^iphone[\s-]*(?P<model>[1-9]\d?)$",
    re.IGNORECASE,
)


def _extract_iphone_model_aliases(topic: str) -> Tuple[str, ...]:
    match = _IPHONE_NUMERIC_MODEL_RE.fullmatch(_compact_spaces(topic))
    if not match:
        return ()
    model = match.group("model")
    return (
        f"iPhone {model}",
        f"iPhone-{model}",
        f"苹果iPhone{model}",
        f"苹果 iPhone {model}",
    )


def _extract_topic_aliases(topic: str) -> Tuple[str, ...]:
    model_aliases = _extract_iphone_model_aliases(topic)
    if model_aliases:
        return model_aliases

    direct_parts = re.split(r"[、,，]|\s+[和与及]\s+", topic)
    if len(direct_parts) > 1:
        return _dedupe(
            cleaned
            for part in direct_parts
            if len(cleaned := _compact_spaces(part).rstrip("的")) >= 2
        )

    for match in re.finditer(r"[和与及]", topic):
        left = _compact_spaces(topic[: match.start()]).rstrip("的")
        right = _compact_spaces(topic[match.end() :]).rstrip("的")
        if _has_shared_entity_suffix(left, right):
            return _dedupe((left, right))
    return ()
```

Keep `_strip_topic_suffixes()` anchored and iterative. Do not add iPhone17 to the broad `苹果手机` known-entity aliases; the numeric helper must run only for the explicit model topic.

- [ ] **Step 4: Run the target file and verify GREEN**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_query_contract_brand_extractor.py -q
```

Expected: PASS.

- [ ] **Step 5: Run the QueryContract boundary regression**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_query_contract_boundary.py tests/test_query_contract_brand_extractor.py -q
```

Expected: PASS, including existing 瑞幸、麦当劳、AI、多实体 and explicit-boundary cases.

- [ ] **Step 6: Commit Task 1**

```powershell
git add InsightEngine/utils/query_contract.py tests/test_query_contract_brand_extractor.py
git commit -m "fix(insight): parse feedback audience intent"
```

### Task 2: Separate Realtime Provenance from Body Relevance

**Files:**
- Modify: `InsightEngine/utils/topic_filter.py:8-258`
- Modify: `InsightEngine/tools/search.py:73-126,589-865`
- Modify: `InsightEngine/agent.py:207-238,246-316,453-479`
- Test: `tests/test_insight_topic_filter.py`
- Test: `tests/test_insight_realtime_query.py`

- [ ] **Step 1: Write the failing TopicFilter tests**

Import the new outcome function in `tests/test_insight_topic_filter.py` and add:

```python
from InsightEngine.utils.topic_filter import (
    filter_topic_relevant_results,
    filter_topic_relevant_results_with_stats,
)


def test_source_keyword_alone_is_reported_and_rejected():
    contract = {
        "topic": "iPhone17",
        "topic_aliases": ["iPhone 17", "iPhone-17", "苹果iPhone17"],
        "original_query": "分析iPhone17的大众反馈情况",
    }
    keyword_only = QueryResult(
        platform="weibo",
        content_type="note",
        title_or_content="爵士乐收藏",
        content="适合学习的背景音乐",
        source_keyword="iPhone17",
    )

    outcome = filter_topic_relevant_results_with_stats(
        [keyword_only], contract, crawl_keywords=("iPhone17",)
    )

    assert outcome.results == ()
    assert outcome.body_topic_matches == 0
    assert outcome.keyword_only_hit_dropped == 1


def test_body_alias_requires_current_crawl_provenance_in_realtime_mode():
    contract = {
        "topic": "iPhone17",
        "topic_aliases": ["iPhone 17", "iPhone-17"],
        "original_query": "分析iPhone17用户评价",
    }
    accepted = QueryResult(
        platform="weibo",
        content_type="note",
        title_or_content="iPhone-17 信号实测",
        content="iPhone-17 信号实测",
        source_keyword="iPhone17 反馈",
    )
    stale = QueryResult(
        platform="weibo",
        content_type="note",
        title_or_content="iPhone 17 续航实测",
        content="iPhone 17 续航实测",
        source_keyword="旧任务关键词",
    )

    outcome = filter_topic_relevant_results_with_stats(
        [accepted, stale], contract, crawl_keywords=("iPhone17 反馈",)
    )

    assert outcome.results == (accepted,)
    assert outcome.body_topic_matches == 2
    assert outcome.provenance_mismatch_dropped == 1


def test_structured_iphone_model_matching_rejects_other_models_and_prefixes():
    contract = {
        "topic": "iPhone17",
        "topic_aliases": ["iPhone 17", "iPhone-17", "苹果 iPhone 17"],
        "original_query": "分析iPhone17的大众反馈情况",
    }
    results = [
        QueryResult("wb", "note", "iPhone17 信号体验"),
        QueryResult("wb", "note", "iPhone 17 续航体验"),
        QueryResult("wb", "note", "iPhone-17 价格评价"),
        QueryResult("wb", "note", "iPhone170 配件"),
        QueryResult("wb", "note", "iPhone18 体验"),
        QueryResult("wb", "note", "iPhone17 Pro 体验"),
    ]

    filtered = filter_topic_relevant_results(results, contract)

    assert filtered == results[:3]
```

- [ ] **Step 2: Run the TopicFilter file and verify RED**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_topic_filter.py -q
```

Expected: FAIL because `_as_text()` currently includes `source_keyword`, no diagnostics outcome exists, and structured iPhone17 matching accepts broad/other model text.

- [ ] **Step 3: Implement body/provenance separation with deterministic stats**

In `InsightEngine/utils/topic_filter.py`, add `TopicFilterOutcome`, split `_as_text()` into body and provenance helpers, and make structured contracts use only `topic` plus aliases:

```python
@dataclass(frozen=True)
class TopicFilterOutcome:
    results: Sequence[Any]
    body_topic_matches: int
    keyword_only_hit_dropped: int
    provenance_mismatch_dropped: int
    off_topic_dropped: int


def _body_text(result: Any) -> str:
    if isinstance(result, dict):
        pieces = (
            result.get("title"),
            result.get("content"),
            result.get("raw_content"),
            result.get("url"),
        )
    else:
        pieces = (
            getattr(result, "title_or_content", None),
            getattr(result, "title", None),
            getattr(result, "content", None),
            getattr(result, "raw_content", None),
            getattr(result, "url", None),
        )
    return " ".join(str(piece) for piece in pieces if piece)


def _provenance_keyword(result: Any) -> str:
    if isinstance(result, dict):
        return str(result.get("source_keyword") or "").strip()
    return str(getattr(result, "source_keyword", "") or "").strip()


def _verified_parent_result(result: Any) -> bool:
    if isinstance(result, dict):
        value = result.get
    else:
        value = lambda name, default=None: getattr(result, name, default)
    return (
        str(value("content_type", "") or "").strip().casefold() == "comment"
        and value("parent_subject_verified", False) is True
        and bool(str(value("source_id", "") or "").strip())
        and bool(str(value("parent_source_id", "") or "").strip())
        and bool(str(value("parent_source_table", "") or "").strip())
    )


def _structured_subject_terms(query_contract_or_query: Any) -> Sequence[str]:
    if isinstance(query_contract_or_query, dict):
        topic = query_contract_or_query.get("topic")
        aliases = query_contract_or_query.get("topic_aliases") or ()
    elif not isinstance(query_contract_or_query, str):
        topic = getattr(query_contract_or_query, "topic", None)
        aliases = getattr(query_contract_or_query, "topic_aliases", ()) or ()
    else:
        return ()
    return tuple(
        dict.fromkeys(
            str(value).strip()
            for value in (topic, *aliases)
            if str(value or "").strip()
        )
    )


def _iphone_model_number(term: str) -> str:
    normalized = _normalize(term).removeprefix("苹果")
    match = re.fullmatch(r"iphone(?P<model>[1-9]\d?)", normalized)
    return match.group("model") if match else ""


def _matches_subject_term(text: str, term: str) -> bool:
    model = _iphone_model_number(term)
    if model:
        pattern = re.compile(
            rf"(?<![a-z0-9])(?:苹果\s*)?i[\s-]*phone[\s-]*{model}"
            rf"(?![0-9a-z])"
            rf"(?![\s-]*(?:pro(?:\s*max)?|max|plus|mini|pm)\b)",
            re.IGNORECASE,
        )
        return bool(pattern.search(text))
    normalized_term = _normalize(term)
    return bool(normalized_term and normalized_term in _normalize(text))


def _body_matches(text: str, query_contract_or_query: Any) -> bool:
    structured_terms = _structured_subject_terms(query_contract_or_query)
    if structured_terms:
        return any(_matches_subject_term(text, term) for term in structured_terms)
    terms = build_topic_terms(query_contract_or_query)
    if _is_apple_phone_terms(terms):
        return _is_apple_phone_relevant_text(text, terms)
    return not terms.strong_terms or _has_any_term(text, terms.strong_terms)


def is_topic_relevant_result(
    result: Any,
    query_contract_or_query: Any,
    generated_query: str = "",
) -> bool:
    text = _body_text(result)
    if not text.strip():
        return False
    if _verified_parent_result(result):
        return True
    if _has_any_term(text, _NEGATIVE_OFF_TOPIC_TERMS):
        return False
    return _body_matches(text, query_contract_or_query)


def filter_topic_relevant_results_with_stats(
    results: Iterable[Any],
    query_contract_or_query: Any,
    generated_query: str = "",
    crawl_keywords: Sequence[str] = (),
) -> TopicFilterOutcome:
    accepted = []
    body_matches = 0
    keyword_only = 0
    provenance_mismatch = 0
    off_topic = 0
    allowed_keywords = {
        str(keyword).strip().casefold()
        for keyword in crawl_keywords
        if str(keyword or "").strip()
    }

    for result in list(results or []):
        body = _body_text(result)
        body_match = (
            bool(body.strip())
            and not _has_any_term(body, _NEGATIVE_OFF_TOPIC_TERMS)
            and _body_matches(body, query_contract_or_query)
        )
        inherited_match = _verified_parent_result(result)
        provenance = _provenance_keyword(result)
        provenance_allowed = (
            not allowed_keywords or provenance.casefold() in allowed_keywords
        )
        if body_match or inherited_match:
            body_matches += int(body_match)
            if provenance_allowed:
                accepted.append(result)
            else:
                provenance_mismatch += 1
            continue
        if provenance and (
            provenance.casefold() in allowed_keywords
            or _body_matches(provenance, query_contract_or_query)
        ):
            keyword_only += 1
        else:
            off_topic += 1

    return TopicFilterOutcome(
        results=tuple(accepted),
        body_topic_matches=body_matches,
        keyword_only_hit_dropped=keyword_only,
        provenance_mismatch_dropped=provenance_mismatch,
        off_topic_dropped=off_topic,
    )


def filter_topic_relevant_results(
    results: Iterable[Any],
    query_contract_or_query: Any,
    generated_query: str = "",
) -> List[Any]:
    outcome = filter_topic_relevant_results_with_stats(
        results,
        query_contract_or_query,
        generated_query=generated_query,
    )
    return list(outcome.results)
```

Do not use `source_keyword` in `_body_text()` and do not add it to EvidenceAdmission later.

- [ ] **Step 4: Run the TopicFilter file and verify GREEN**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_topic_filter.py -q
```

Expected: PASS.

- [ ] **Step 5: Write failing realtime SQL and parent-validation tests**

Strengthen `test_realtime_parent_sql_requires_window_and_source_keyword_with_and` in `tests/test_insight_realtime_query.py` and add the application-level guard:

```python
def test_realtime_parent_sql_keeps_provenance_out_of_body_or_clause():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }
    db = _db(columns)

    db.search_topic_realtime(
        topic="iPhone17",
        topic_aliases=("iPhone 17", "iPhone-17"),
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=("iPhone17", "iPhone17 反馈"),
        platforms=("wb",),
    )

    parent_query, params = db._captured[0]
    metadata_sql, body_sql = parent_query.split(") AND (", 1)
    assert "`source_keyword` IN" in metadata_sql
    assert "source_keyword" not in body_sql
    assert "`content` LIKE :topic_0" in body_sql
    assert "`content` LIKE :topic_1" in body_sql
    assert "`content` LIKE :topic_2" in body_sql
    assert params["topic_0"] == "%iPhone17%"
    assert params["topic_1"] == "%iPhone 17%"
    assert params["topic_2"] == "%iPhone-17%"


def test_realtime_rejects_keyword_only_parent_even_if_database_stub_returns_it():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())
    db._execute_query = lambda query, params=None: [{
        "id": 1,
        "note_id": "wb-noise-1",
        "content": "适合学习的爵士背景音乐",
        "note_url": "https://weibo.test/noise",
        "create_date_time": "2026-08-14 10:00:01",
        "last_modify_ts": 1786701601000,
        "source_keyword": "iPhone17",
    }]

    response = db.search_topic_realtime(
        topic="iPhone17",
        topic_aliases=("iPhone 17", "iPhone-17"),
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=("iPhone17",),
        platforms=("wb",),
    )

    assert response.results == []
    assert response.parameters["raw_database_results"] == 1
    assert response.parameters["body_topic_matches"] == 0
    assert response.parameters["keyword_only_hit_dropped"] == 1
```

- [ ] **Step 6: Run the realtime file and verify RED**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_query.py -q
```

Expected: FAIL because `search_topic_realtime()` has no `topic_aliases` argument, duplicates the provenance clause in `topic_clauses`, and trusts mocked rows without a body check.

- [ ] **Step 7: Implement SQL AND semantics, alias parameters, post-query validation, and counters**

In `InsightEngine/tools/search.py`, rename every realtime mapping key from `topic_fields` to `body_fields` and remove `source_keyword` from those tuples. Extend the signature and initialize count-only diagnostics:

```diff
# Apply these exact key/value replacements inside the existing dictionaries.
- "topic_fields": ("content", "source_keyword"),
+ "body_fields": ("content",),
- "topic_fields": ("title", "desc", "content_text", "source_keyword"),
+ "body_fields": ("title", "desc", "content_text"),
- "topic_fields": ("title", "desc", "source_keyword"),
+ "body_fields": ("title", "desc"),
- "topic_fields": ("title", "desc", "tag_list", "source_keyword"),
+ "body_fields": ("title", "desc", "tag_list"),
```

The third replacement applies to bili, dy, kuaishou, and tieba. The trusted table, ID, URL, and time mappings remain unchanged.

```python
def search_topic_realtime(
    self,
    topic: str,
    crawl_started_at: str,
    crawl_finished_at: str,
    crawl_keywords: Sequence[str],
    platforms: Sequence[str],
    topic_aliases: Sequence[str] = (),
    limit_per_table: int = 100,
    publication_start_date: Optional[str] = None,
    publication_end_date: Optional[str] = None,
    platform_windows: Optional[Dict[str, Dict[str, str]]] = None,
) -> DBResponse:
    subject_terms = self._normalize_realtime_keywords((topic, *topic_aliases))
    params_for_log = {
        "topic": topic,
        "topic_aliases": list(topic_aliases or ()),
        "crawl_started_at": crawl_started_at,
        "crawl_finished_at": crawl_finished_at,
        "crawl_keywords": list(crawl_keywords or ()),
        "platforms": list(platforms or ()),
        "limit_per_table": limit_per_table,
        "publication_start_date": publication_start_date,
        "publication_end_date": publication_end_date,
        "platform_windows": platform_windows or {},
        "raw_database_results": 0,
        "body_topic_matches": 0,
        "keyword_only_hit_dropped": 0,
        "parent_verified_comments": 0,
    }
```

Build the parent clauses with provenance only in `meta_clauses`:

```python
body_fields = [
    field for field in config["body_fields"] if field in columns
]
topic_params: Dict[str, Any] = {"limit": max(1, int(limit_per_table))}
topic_clauses: List[str] = []
for term_index, subject_term in enumerate(subject_terms):
    parameter = f"topic_{term_index}"
    topic_params[parameter] = f"%{subject_term}%"
    topic_clauses.extend(
        f"`{field}` LIKE :{parameter}" for field in body_fields
    )

keyword_names = []
for index, keyword in enumerate(keywords):
    name = f"crawl_keyword_{index}"
    keyword_names.append(f":{name}")
    topic_params[name] = keyword
meta_clauses.append(
    f"`source_keyword` IN ({', '.join(keyword_names)})"
)

where_clause = (
    f"({' AND '.join(meta_clauses)}) AND ({' OR '.join(topic_clauses)})"
)
```

After `_execute_query`, construct a `QueryResult`, pass it through `filter_topic_relevant_results_with_stats(..., crawl_keywords=keywords)`, and only then add its row to `parent_by_id`:

```python
parents = self._execute_query(query, topic_params)
params_for_log["raw_database_results"] += len(parents)

parent_by_id: Dict[str, Dict[str, Any]] = {}
filter_contract = {
    "topic": topic,
    "topic_aliases": tuple(topic_aliases or ()),
    "original_query": topic,
}
for row in parents:
    publish_time = self._to_datetime(row.get(config["publish"]))
    if (publication_start_date or publication_end_date) and publish_time is None:
        continue
    parent_id = row.get(config["parent_id"])
    if parent_id is None:
        continue
    title, body, display_text = self._extract_table_text(row, parent_table)
    parent_result = QueryResult(
        platform=config["result_platform"],
        content_type=config["content_type"],
        title_or_content=display_text,
        title=title,
        content=body,
        author_nickname=(
            row.get("nickname")
            or row.get("user_nickname")
            or row.get("user_name")
        ),
        url=row.get(config["url"]) or row.get("url"),
        publish_time=publish_time,
        engagement=self._extract_engagement(row),
        source_keyword=row.get("source_keyword"),
        source_table=parent_table,
        source_id=self._extract_source_id(row, parent_table),
    )
    outcome = filter_topic_relevant_results_with_stats(
        [parent_result],
        filter_contract,
        crawl_keywords=keywords,
    )
    params_for_log["body_topic_matches"] += outcome.body_topic_matches
    params_for_log["keyword_only_hit_dropped"] += (
        outcome.keyword_only_hit_dropped
    )
    if not outcome.results:
        continue
    parent_by_id[str(parent_id)] = row
    results.append(parent_result)
```

After comment `_execute_query`, increment `raw_database_results` by `len(comments)`:

```python
comments = self._execute_query(comment_query, comment_params)
params_for_log["raw_database_results"] += len(comments)
```

This application-level check is required even though SQL has the same invariant, because mocked adapters and future backend changes must fail closed.

In `InsightEngine/agent.py`, pass aliases into the database call:

```python
response = self.search_agency.search_topic_realtime(
    topic=topic_anchor,
    topic_aliases=topic_aliases,
    limit_per_table=limit_per_table,
    **realtime_kwargs,
)
```

Import `filter_topic_relevant_results_with_stats()` and replace `_filter_search_response_by_topic()` with:

```python
def _filter_search_response_by_topic(
    self,
    response: DBResponse,
    topic_contract: Any,
    generated_query: str,
) -> DBResponse:
    """Keep only body-grounded or verified-parent evidence."""
    if not response or not getattr(response, "results", None):
        return response

    if isinstance(topic_contract, str):
        topic_anchor_for_log = topic_contract
        filter_contract = {
            "topic": topic_contract,
            "topic_aliases": (),
            "original_query": topic_contract,
        }
    else:
        filter_contract = topic_contract
        topic_anchor_for_log = (
            topic_contract.get("topic", "")
            if isinstance(topic_contract, dict)
            else getattr(topic_contract, "topic", "")
        )

    original_count = len(response.results)
    parameters = getattr(response, "parameters", None)
    realtime = response.tool_name == "search_topic_realtime"
    crawl_keywords = (
        tuple(parameters.get("crawl_keywords", ()) or ())
        if realtime and parameters is not None
        else ()
    )
    outcome = filter_topic_relevant_results_with_stats(
        response.results,
        filter_contract,
        generated_query=generated_query,
        crawl_keywords=crawl_keywords,
    )
    response.results = list(outcome.results)
    response.results_count = len(response.results)
    if parameters is not None:
        parameters["topic_anchor"] = topic_anchor_for_log
        if isinstance(filter_contract, dict):
            parameters["topic_aliases"] = list(
                filter_contract.get("topic_aliases", ())
            )
            parameters["facets"] = list(filter_contract.get("facets", ()))
        parameters["topic_filtered_count"] = original_count - len(response.results)
        parameters.setdefault("body_topic_matches", outcome.body_topic_matches)
        parameters["keyword_only_hit_dropped"] = int(
            parameters.get("keyword_only_hit_dropped", 0) or 0
        ) + outcome.keyword_only_hit_dropped
        parameters["provenance_mismatch_dropped"] = int(
            parameters.get("provenance_mismatch_dropped", 0) or 0
        ) + outcome.provenance_mismatch_dropped
    if original_count != len(response.results):
        logger.warning(
            "Topic filter counts: dropped={} keyword_only_hit_dropped={} "
            "provenance_mismatch_dropped={}",
            original_count - len(response.results),
            outcome.keyword_only_hit_dropped,
            outcome.provenance_mismatch_dropped,
        )
    return response
```

Realtime calls enforce crawl provenance; non-realtime filtering remains body-only.

Add the required partial-platform test to `tests/test_insight_realtime_query.py`:

```python
def test_one_platform_failure_does_not_discard_other_verified_results():
    db = object.__new__(MediaCrawlerDB)
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
    }

    def get_columns(table):
        if table == "xhs_note":
            raise RuntimeError("xhs unavailable")
        return columns.get(table, set())

    def execute(query, params=None):
        if "FROM `weibo_note`" in query:
            return [{
                "id": 1,
                "note_id": "wb-1",
                "content": "iPhone17 信号体验",
                "note_url": "https://weibo.test/1",
                "create_date_time": "2026-08-14 10:00:01",
                "last_modify_ts": 1786701601000,
                "source_keyword": "iPhone17",
            }]
        return []

    db._get_table_columns = get_columns
    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="iPhone17",
        crawl_started_at="2026-08-14T10:00:00.123Z",
        crawl_finished_at="2026-08-14T10:00:02.456Z",
        crawl_keywords=("iPhone17",),
        platforms=("xhs", "wb"),
    )

    assert [item.source_id for item in response.results] == ["wb-1"]
    assert any("xhs parent" in item for item in response.parameters["realtime_errors"])
```

- [ ] **Step 8: Run realtime and TopicFilter files and verify GREEN**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_query.py tests/test_insight_topic_filter.py -q
```

Expected: PASS.

- [ ] **Step 9: Commit Task 2**

```powershell
git add InsightEngine/utils/topic_filter.py InsightEngine/tools/search.py InsightEngine/agent.py tests/test_insight_topic_filter.py tests/test_insight_realtime_query.py
git commit -m "fix(insight): separate crawl provenance from body relevance"
```

### Task 3: Carry Verified Parent Identity Through the Evidence Chain

**Files:**
- Modify: `InsightEngine/tools/search.py:42-59,756-859`
- Modify: `InsightEngine/agent.py:528-548,940-956`
- Modify: `InsightEngine/state/state.py:21-85,113-134`
- Test: `tests/test_insight_source_identity.py`
- Test: `tests/test_insight_topic_filter.py`
- Test: `tests/test_search_history_provenance.py`

- [ ] **Step 1: Write failing parent-binding and state-roundtrip tests**

Extend `test_realtime_parent_and_comment_keep_distinct_native_ids` in `tests/test_insight_source_identity.py`:

```python
assert comment.parent_source_id == "wb-native-1"
assert comment.parent_source_table == "weibo_note"
assert comment.parent_subject_verified is True
```

Add a mismatch test:

```python
def test_realtime_comment_cannot_bind_to_a_parent_not_selected_in_this_run():
    columns = {
        "weibo_note": {
            "note_id", "content", "note_url", "create_date_time",
            "last_modify_ts", "source_keyword",
        },
        "weibo_note_comment": {
            "comment_id", "note_id", "content", "create_date_time",
            "last_modify_ts",
        },
    }
    db = object.__new__(MediaCrawlerDB)
    db._get_table_columns = lambda table: columns.get(table, set())

    def execute(query, params=None):
        if "FROM `weibo_note`" in query:
            return [{
                "id": 1,
                "note_id": "parent-1",
                "content": "iPhone17 信号体验",
                "note_url": "https://weibo.test/parent-1",
                "create_date_time": "2026-08-20 10:00:00",
                "last_modify_ts": 1787191200000,
                "source_keyword": "iPhone17",
            }]
        if "FROM `weibo_note_comment`" in query:
            return [{
                "id": 2,
                "comment_id": "comment-2",
                "note_id": "different-parent",
                "content": "信号差",
                "create_date_time": "2026-08-20 10:10:00",
                "last_modify_ts": 1787191800000,
            }]
        return []

    db._execute_query = execute
    response = db.search_topic_realtime(
        topic="iPhone17",
        crawl_started_at="2026-08-20T09:59:00",
        crawl_finished_at="2026-08-20T10:20:00",
        crawl_keywords=("iPhone17",),
        platforms=("wb",),
    )

    assert [item.content_type for item in response.results] == ["note"]
    assert response.parameters["parent_verified_comments"] == 0
```

Add to `tests/test_search_history_provenance.py`:

```python
def test_search_history_roundtrip_retains_verified_parent_binding():
    research = Research()
    research.add_search_results(
        "iPhone17 反馈",
        [{
            "title": "",
            "content": "信号差",
            "url": "https://weibo.test/parent-1",
            "platform": "weibo",
            "source_table": "weibo_note_comment",
            "content_type": "comment",
            "source_id": "comment-1",
            "parent_source_id": "parent-1",
            "parent_source_table": "weibo_note",
            "parent_subject_verified": True,
        }],
    )

    restored = Research.from_dict(research.to_dict())
    item = restored.search_history[0]

    assert item.parent_source_id == "parent-1"
    assert item.parent_source_table == "weibo_note"
    assert item.parent_subject_verified is True
```

Add to `tests/test_insight_topic_filter.py` to prove the prefilter does not discard a correctly bound comment before EvidenceAdmission:

```python
def test_verified_parent_comment_survives_topic_prefilter_without_subject_text():
    comment = QueryResult(
        platform="weibo",
        content_type="comment",
        title_or_content="信号差",
        content="信号差",
        source_keyword="iPhone17",
        source_table="weibo_note_comment",
        source_id="comment-1",
        parent_source_id="post-1",
        parent_source_table="weibo_note",
        parent_subject_verified=True,
    )
    contract = {
        "topic": "iPhone17",
        "topic_aliases": ["iPhone 17", "iPhone-17"],
        "original_query": "分析iPhone17的大众反馈情况",
    }

    outcome = filter_topic_relevant_results_with_stats(
        [comment], contract, crawl_keywords=("iPhone17",)
    )

    assert outcome.results == (comment,)
    assert outcome.body_topic_matches == 0
    assert outcome.keyword_only_hit_dropped == 0
```

- [ ] **Step 2: Run each target file separately and verify RED**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_source_identity.py -q
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_topic_filter.py -q
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_search_history_provenance.py -q
```

Expected: all three commands FAIL because `QueryResult` and `Search` do not define the parent fields.

- [ ] **Step 3: Add trusted parent fields and populate them only from selected parents**

Extend `QueryResult` in `InsightEngine/tools/search.py`:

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
    source_id: str = ""
    evidence_id: str = ""
    evidence_ids: Tuple[str, ...] = field(default_factory=tuple)
    parent_source_id: str = ""
    parent_source_table: str = ""
    parent_subject_verified: bool = False
```

When appending a realtime comment, use the already body-validated `parent_by_id` entry:

```python
parent_source_id = self._extract_source_id(parent, parent_table)
comment_result = QueryResult(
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
    source_keyword=parent.get("source_keyword") or "",
    source_table=comment_table,
    source_id=self._extract_source_id(row, comment_table),
    parent_source_id=parent_source_id,
    parent_source_table=parent_table,
    parent_subject_verified=bool(parent_source_id),
)
if comment_result.parent_subject_verified:
    results.append(comment_result)
    params_for_log["parent_verified_comments"] += 1
```

Do not default comment `source_keyword` to `topic`; an absent provenance value must stay absent rather than being manufactured.

- [ ] **Step 4: Propagate parent metadata through evidence conversion and `Search` state**

Add to `DeepSearchAgent._search_result_to_evidence()` and structured evidence conversion in `InsightEngine/agent.py`:

```python
"parent_source_id": getattr(result, "parent_source_id", "") or "",
"parent_source_table": getattr(result, "parent_source_table", "") or "",
"parent_subject_verified": (
    getattr(result, "parent_subject_verified", False) is True
),
```

For mapping-based structured records use:

```python
"parent_source_id": str(record.get("parent_source_id") or ""),
"parent_source_table": str(record.get("parent_source_table") or ""),
"parent_subject_verified": record.get("parent_subject_verified") is True,
```

Extend `Search` and all three conversion sites in `InsightEngine/state/state.py`:

```python
parent_source_id: str = ""
parent_source_table: str = ""
parent_subject_verified: bool = False
```

`Search.to_dict()` must emit all three fields:

```python
"parent_source_id": self.parent_source_id,
"parent_source_table": self.parent_source_table,
"parent_subject_verified": self.parent_subject_verified is True,
```

`Search.from_dict()` must use `data`:

```python
parent_source_id=data.get("parent_source_id", ""),
parent_source_table=data.get("parent_source_table", ""),
parent_subject_verified=data.get("parent_subject_verified") is True,
```

`Research.add_search_results()` must use its `result` mapping:

```python
parent_source_id=result.get("parent_source_id", ""),
parent_source_table=result.get("parent_source_table", ""),
parent_subject_verified=result.get("parent_subject_verified") is True,
```

- [ ] **Step 5: Run the two target files and verify GREEN**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_source_identity.py tests/test_insight_topic_filter.py tests/test_search_history_provenance.py -q
```

Expected: PASS.

- [ ] **Step 6: Commit Task 3**

```powershell
git add InsightEngine/tools/search.py InsightEngine/agent.py InsightEngine/state/state.py tests/test_insight_source_identity.py tests/test_insight_topic_filter.py tests/test_search_history_provenance.py
git commit -m "feat(insight): preserve verified comment parent binding"
```

### Task 4: Admit Substantive Feedback Comments Through Verified Parents

**Files:**
- Modify: `InsightEngine/utils/evidence_admission.py:66-160`
- Test: `tests/test_insight_evidence_admission.py`

- [ ] **Step 1: Write failing EvidenceAdmission tests**

Add to `tests/test_insight_evidence_admission.py`:

```python
import pytest


def iphone_feedback_contract():
    return QueryContract.from_components(
        original_query="分析iPhone17的大众反馈情况",
        topic="iPhone17",
        topic_aliases=(
            "iPhone 17",
            "iPhone-17",
            "苹果iPhone17",
            "苹果 iPhone 17",
        ),
        facets=("反馈",),
    )


def test_verified_parent_allows_substantive_comment_to_inherit_subject_and_feedback():
    result = EvidenceAdmissionPolicy(iphone_feedback_contract()).evaluate(
        evidence(
            "",
            "信号差",
            content_type="comment",
            source_id="comment-1",
            source_table="weibo_note_comment",
            parent_source_id="post-1",
            parent_source_table="weibo_note",
            parent_subject_verified=True,
            source_keyword="iPhone17",
        )
    )

    assert result.accepted is True
    assert result.reason_codes == ()
    assert "反馈" in result.matched_facets


@pytest.mark.parametrize(
    "overrides",
    [
        {"parent_subject_verified": False},
        {"parent_source_id": ""},
        {"parent_source_table": ""},
        {"source_id": ""},
    ],
)
def test_comment_without_complete_verified_parent_binding_cannot_inherit(overrides):
    payload = evidence(
        "",
        "信号差",
        content_type="comment",
        source_id="comment-1",
        source_table="weibo_note_comment",
        parent_source_id="post-1",
        parent_source_table="weibo_note",
        parent_subject_verified=True,
        source_keyword="iPhone17",
    )
    payload.update(overrides)

    result = EvidenceAdmissionPolicy(iphone_feedback_contract()).evaluate(payload)

    assert result.accepted is False
    assert "SUBJECT_MISSING" in result.reason_codes


def test_verified_parent_does_not_rescue_empty_or_advertising_comment():
    policy = EvidenceAdmissionPolicy(iphone_feedback_contract())
    empty = policy.evaluate(
        evidence(
            "", "好", content_type="comment", source_id="comment-1",
            parent_source_id="post-1", parent_source_table="weibo_note",
            parent_subject_verified=True,
        )
    )
    advertisement = policy.evaluate(
        evidence(
            "", "加微信购买", content_type="comment", source_id="comment-2",
            parent_source_id="post-1", parent_source_table="weibo_note",
            parent_subject_verified=True,
        )
    )

    assert "CONTENT_TOO_WEAK" in empty.reason_codes
    assert "CONTENT_TOO_WEAK" in advertisement.reason_codes


def test_parent_post_still_requires_body_subject_not_source_keyword():
    result = EvidenceAdmissionPolicy(iphone_feedback_contract()).evaluate(
        evidence(
            "爵士乐收藏",
            "适合学习的背景音乐",
            source_keyword="iPhone17",
            parent_subject_verified=True,
        )
    )

    assert result.accepted is False
    assert "SUBJECT_MISSING" in result.reason_codes
```

- [ ] **Step 2: Run the target file and verify RED**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_evidence_admission.py -q
```

Expected: FAIL because comments cannot inherit subject, verified comments do not satisfy feedback without a literal feedback term, and the generic six-character threshold rejects `信号差` without comment-aware handling.

- [ ] **Step 3: Implement exact verified-parent inheritance**

In `InsightEngine/utils/evidence_admission.py`, import the shared structured body matcher from `topic_filter` and add explicit helpers:

```python
_COMMENT_AD_TERMS = (
    "加微信",
    "私聊购买",
    "代购",
    "返利",
    "刷单",
    "联系方式",
)


def _verified_parent_binding(evidence: Mapping[str, Any]) -> bool:
    return (
        str(evidence.get("content_type") or "").strip().casefold() == "comment"
        and evidence.get("parent_subject_verified") is True
        and bool(str(evidence.get("source_id") or "").strip())
        and bool(str(evidence.get("parent_source_id") or "").strip())
        and bool(str(evidence.get("parent_source_table") or "").strip())
    )


def _substantive_body(evidence: Mapping[str, Any]) -> bool:
    body = " ".join(
        str(evidence.get(field) or "")
        for field in ("title", "content", "raw_content")
    )
    normalized_body = _normalize(body)
    if any(_normalize(term) in normalized_body for term in _COMMENT_AD_TERMS):
        return False
    without_tags = _TAG_RE.sub(" ", body)
    meaningful = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", without_tags)
    minimum = 3 if str(evidence.get("content_type") or "").casefold() == "comment" else 6
    return len(meaningful) >= minimum
```

Update `EvidenceAdmissionPolicy.evaluate()` so only a complete verified binding can replace the comment's own subject match, and so that same comment counts as feedback:

```python
text = _evidence_text(evidence)
content_type = str(evidence.get("content_type") or "").strip().lower()
substantive = _substantive_body(evidence)
verified_comment = _verified_parent_binding(evidence) and substantive
subject_match = body_matches_subject(text, self.contract)

reasons = []
if not subject_match and not verified_comment:
    reasons.append("SUBJECT_MISSING")

matched = []
normalized = _normalize(text)
product_match = any(_normalize(term) in normalized for term in _PRODUCT_TERMS)
feedback_match = any(_normalize(term) in normalized for term in _FEEDBACK_TERMS)
if product_match or (
    content_type in _AUTHORITATIVE_PRODUCT_TYPES and substantive
):
    matched.append("新品")
if feedback_match or verified_comment:
    matched.append("反馈")

if self.required_facet_groups and not any(
    group in matched for group in self.required_facet_groups
):
    reasons.append("FACET_MISSING")
if not substantive:
    reasons.append("CONTENT_TOO_WEAK")
```

Export a public wrapper from `topic_filter.py` and keep `_evidence_text()` exactly limited to `title`, `content`, `raw_content`, `url`, and `author`:

```python
def body_matches_subject(text: str, query_contract_or_query: Any) -> bool:
    """Match only factual body text against topic and strict aliases."""
    if not str(text or "").strip():
        return False
    return _body_matches(str(text), query_contract_or_query)
```

Never add `source_keyword` or parent body text to `_evidence_text()`.

- [ ] **Step 4: Run the target file and verify GREEN**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_evidence_admission.py -q
```

Expected: PASS.

- [ ] **Step 5: Run the focused semantic regression**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_evidence_admission.py tests/test_insight_topic_filter.py tests/test_insight_source_identity.py -q
```

Expected: PASS.

- [ ] **Step 6: Commit Task 4**

```powershell
git add InsightEngine/utils/evidence_admission.py InsightEngine/utils/topic_filter.py tests/test_insight_evidence_admission.py
git commit -m "fix(insight): admit feedback from verified parent comments"
```

### Task 5: Add Count-Only Diagnostics and Verify `search_history` End to End

**Files:**
- Modify: `InsightEngine/agent.py:207-238,550-598,1123-1168`
- Test: `tests/test_insight_evidence_catalog_agent.py`
- Test: `tests/test_insight_realtime_query.py`

- [ ] **Step 1: Write failing admission-diagnostics tests**

Add to `tests/test_insight_evidence_catalog_agent.py`:

```python
def test_admission_logs_counts_without_source_bodies(monkeypatch):
    agent = make_agent()
    paragraph_index = agent.state.add_paragraph("新品反馈", "新品和反馈")
    messages = []

    def capture(message, *args):
        rendered = str(message)
        for value in args:
            rendered = rendered.replace("{}", str(value), 1)
        messages.append(rendered)

    monkeypatch.setattr("InsightEngine.agent.logger.info", capture)
    accepted = agent._register_evidence_results(
        paragraph_index,
        "星巴克八月新品反馈",
        [
            evidence(1),
            {
                **evidence(2),
                "title": "爵士乐收藏",
                "content": "适合学习的背景音乐",
                "source_keyword": "星巴克八月新品反馈",
            },
            {
                **evidence(3),
                "title": "星巴克门店日常",
                "content": "员工排班记录",
            },
        ],
    )

    joined = "\n".join(messages)
    assert len(accepted) == 1
    assert "admission_rejected_subject=1" in joined
    assert "admission_rejected_facet=2" in joined
    assert "accepted_search_history=1" in joined
    assert "适合学习的背景音乐" not in joined
    assert "员工排班记录" not in joined
```

Add this end-to-end conversion test to `tests/test_insight_evidence_catalog_agent.py` and import `QueryResult`:

```python
from InsightEngine.tools.search import QueryResult


def test_verified_parent_comment_enters_search_history_with_binding():
    agent = make_agent()
    agent.query_contract = QueryContract.from_components(
        original_query="分析iPhone17的大众反馈情况",
        topic="iPhone17",
        topic_aliases=("iPhone 17", "iPhone-17", "苹果iPhone17"),
        facets=("反馈",),
    )
    agent.state = State(query=agent.query_contract.original_query)
    paragraph_index = agent.state.add_paragraph("用户反馈", "反馈事实")
    comment = QueryResult(
        platform="weibo",
        content_type="comment",
        title_or_content="信号差",
        content="信号差",
        url="https://weibo.test/post-1",
        source_keyword="iPhone17",
        source_table="weibo_note_comment",
        source_id="comment-1",
        parent_source_id="post-1",
        parent_source_table="weibo_note",
        parent_subject_verified=True,
    )
    raw = DeepSearchAgent._search_result_to_evidence(comment, "iPhone17 反馈")

    accepted = agent._register_evidence_results(
        paragraph_index, "iPhone17 反馈", [raw]
    )

    assert len(accepted) == 1
    history = agent.state.paragraphs[paragraph_index].research.search_history
    assert len(history) == 1
    assert history[0].content == "信号差"
    assert history[0].parent_source_id == "post-1"
    assert history[0].parent_subject_verified is True
```

- [ ] **Step 2: Run each target file separately and verify RED**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_evidence_catalog_agent.py -q
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_realtime_query.py -q
```

Expected: the diagnostics test FAILS because `_register_evidence_results()` logs each rejection but not aggregate stable counters. The pipeline assertion fails until every Task 2-4 field is connected.

- [ ] **Step 3: Aggregate admission counters without logging evidence bodies**

In `DeepSearchAgent._register_evidence_results()`, replace per-record-only diagnostics with aggregate counters while preserving the existing reject-before-register ordering:

```python
def _register_evidence_results(
    self,
    paragraph_index: int,
    search_query: str,
    search_results: List[Dict[str, Any]],
    *,
    enforce_admission: bool = True,
) -> List[Dict[str, Any]]:
    """Admit and register evidence before it mutates paragraph state."""
    paragraph = self.state.paragraphs[paragraph_index]
    rows = list(search_results or [])
    if self.state.evidence_catalog_mode == "legacy":
        paragraph.research.add_search_results(search_query, rows)
        return rows

    contract = self._query_contract()
    policy = EvidenceAdmissionPolicy(contract)
    admission_rejected_subject = 0
    admission_rejected_facet = 0
    history_before = len(paragraph.research.search_history)
    accepted = []
    for raw in rows:
        if enforce_admission:
            decision = policy.evaluate(raw)
            if not decision.accepted:
                admission_rejected_subject += int(
                    "SUBJECT_MISSING" in decision.reason_codes
                )
                admission_rejected_facet += int(
                    "FACET_MISSING" in decision.reason_codes
                )
                continue
        registration = self.state.evidence_catalog.register(raw)
        entry = next(
            item
            for item in self.state.evidence_catalog.entries
            if item.evidence_key == registration.evidence_key
        )
        enriched = dict(raw)
        enriched.update(
            {
                "source_id": entry.source_id,
                "evidence_key": entry.evidence_key,
                "citation_id": entry.citation_id,
                "evidence_ids": list(entry.evidence_ids),
            }
        )
        paragraph.research.add_evidence_ref(entry.evidence_key)
        paragraph.research.add_search_results(search_query, [enriched])
        accepted.append(enriched)

    self.state.evidence_ids = list(self.state.evidence_catalog.evidence_ids)
    accepted_search_history = (
        len(paragraph.research.search_history) - history_before
    )
    logger.info(
        "证据准入计数: paragraph={} admission_rejected_subject={} "
        "admission_rejected_facet={} accepted_search_history={}",
        paragraph_index,
        admission_rejected_subject,
        admission_rejected_facet,
        accepted_search_history,
    )
    return accepted
```

At the end of `search_topic_realtime()`, emit one count-only line from `params_for_log`:

```python
logger.info(
    "Realtime evidence counts: raw_database_results={} body_topic_matches={} "
    "keyword_only_hit_dropped={} parent_verified_comments={}",
    params_for_log["raw_database_results"],
    params_for_log["body_topic_matches"],
    params_for_log["keyword_only_hit_dropped"],
    params_for_log["parent_verified_comments"],
)
```

Do not log titles, content, comments, prompt text, cookies, or credentials in either line.

- [ ] **Step 4: Run the two target files and verify GREEN**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_insight_evidence_catalog_agent.py tests/test_insight_realtime_query.py -q
```

Expected: PASS.

- [ ] **Step 5: Run the full focused regression for this change**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m pytest tests/test_query_contract_brand_extractor.py tests/test_query_contract_boundary.py tests/test_insight_topic_filter.py tests/test_insight_realtime_query.py tests/test_insight_realtime_publication_guard.py tests/test_insight_douyin_time_units.py tests/test_insight_source_identity.py tests/test_search_history_provenance.py tests/test_insight_evidence_admission.py tests/test_insight_evidence_catalog_agent.py tests/test_insight_evidence_guard.py -q
```

Expected: PASS. `test_insight_evidence_guard.py` must still prove that zero accepted original evidence blocks report generation.

- [ ] **Step 6: Run syntax and diff hygiene checks**

Run:

```powershell
C:\Users\admin\anaconda3\envs\bettafish\python.exe -m compileall -q InsightEngine
git diff --check -- InsightEngine/utils/query_contract.py InsightEngine/utils/topic_filter.py InsightEngine/utils/evidence_admission.py InsightEngine/tools/search.py InsightEngine/agent.py InsightEngine/state/state.py tests/test_query_contract_brand_extractor.py tests/test_insight_topic_filter.py tests/test_insight_realtime_query.py tests/test_insight_source_identity.py tests/test_search_history_provenance.py tests/test_insight_evidence_admission.py tests/test_insight_evidence_catalog_agent.py
```

Expected: both commands exit 0 with no output from `git diff --check`.

- [ ] **Step 7: Commit Task 5**

```powershell
git add InsightEngine/agent.py InsightEngine/tools/search.py tests/test_insight_evidence_catalog_agent.py tests/test_insight_realtime_query.py
git commit -m "test(insight): verify feedback evidence admission pipeline"
```

## Final Acceptance

- [ ] Both `分析iPhone17大众反馈情况` and `分析iPhone17的大众反馈情况` produce `topic=iPhone17`.
- [ ] The exact iPhone17 aliases are present; broad `iPhone`, `苹果手机`, other generations, and Pro variants are absent.
- [ ] Realtime SQL contains provenance in the metadata `AND` side only and body fields in the subject `OR` side only.
- [ ] A keyword-only parent is rejected even when a database adapter returns it unexpectedly.
- [ ] A comment inherits subject only from a parent selected and body-verified in the same realtime query.
- [ ] A complete verified-parent binding plus substantive comment text satisfies the feedback facet without requiring the comment to repeat the subject or a literal `反馈` word.
- [ ] `source_keyword` remains provenance and never enters body matching or `_evidence_text()`.
- [ ] Accepted evidence enters the report-scoped catalog and `search_history`; zero accepted evidence still fails closed through EvidenceGuard.
- [ ] Logs contain only stable counts for raw rows, body matches, keyword-only drops, verified comments, admission rejections, and accepted history.
- [ ] No MindSpider, MediaCrawler, database, external service, Flask, or browser process is started by this plan.
