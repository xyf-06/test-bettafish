# Insight Global Evidence Quality Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every Insight report a single stable evidence catalog, reject off-facet evidence before registration, and fail or degrade explicitly when required evidence coverage is incomplete.

**Architecture:** Raw results pass through an admission decision before an idempotent report-scoped `EvidenceCatalog.register()`. Paragraphs persist `evidence_key` references and resolve immutable globally-numbered EvidencePacks; final formatting validates all citations and emits one report-level index. A separate completeness evaluator measures required fact/feedback coverage so EvidenceGuard remains responsible only for grounding claims already written.

**Tech Stack:** Python dataclasses and standard library normalization/hashing/URL parsing, existing QueryContract/EvidenceGuard/State contracts, pytest.

---

### Task 1: EvidenceCatalog Core

**Files:**
- Create: `InsightEngine/state/evidence_catalog.py`
- Modify: `InsightEngine/state/__init__.py`
- Create: `tests/test_insight_evidence_catalog.py`

- [ ] **Step 1: Write RED tests**

Cover identity precedence (`evidence_id`, platform source identity, normalized URL/content fallback), stable first-registration `Sx`, repeated registration reuse, multiple permanent IDs on one entry, URL normalization, metadata enrichment, identity conflicts, exact sequential citation IDs, pack resolution without renumbering, strict serialization and corrupt restore rejection.

- [ ] **Step 2: Run RED**

Run: `python -m pytest tests/test_insight_evidence_catalog.py -q`

Expected: collection failure because `InsightEngine.state.evidence_catalog` is absent.

- [ ] **Step 3: Implement public contracts**

```python
@dataclass(frozen=True)
class EvidenceCatalogEntry:
    evidence_key: str
    citation_id: str
    evidence_ids: tuple[str, ...]
    platform: str
    source_table: str
    content_type: str
    source_id: str
    url: str
    title: str
    content: str
    author: str
    published_date: str | None


class EvidenceCatalog:
    def register(self, raw_evidence: Mapping[str, Any]) -> EvidenceRegistration: ...
    def resolve(self, evidence_refs: Iterable[str], max_sources=None) -> EvidencePack: ...
    def referenced_sources(self, citation_ids: Iterable[str]) -> EvidencePack: ...
    def to_dict(self) -> dict: ...
    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EvidenceCatalog": ...
```

Never silently merge conflicting nonempty metadata or generate a permanent evidence ID.

- [ ] **Step 4: Run GREEN**

Run: `python -m pytest tests/test_insight_evidence_catalog.py -q`

Expected: PASS.

### Task 2: State Schema and Legacy Boundary

**Files:**
- Modify: `InsightEngine/state/state.py`
- Modify: `InsightEngine/utils/config.py`
- Test: `tests/test_insight_evidence_catalog_state.py`

- [ ] **Step 1: Write RED state tests**

Assert new State defaults to schema v2/global with an empty catalog; Search persists `evidence_key/citation_id/source_id/evidence_ids`; Research refs contain unique evidence keys; State `evidence_ids` is a catalog projection; global round-trip preserves numbering; old states load as legacy and cannot be silently promoted; mode mismatch fails.

- [ ] **Step 2: Implement schema v2**

Add `evidence_schema_version`, `evidence_catalog_mode`, and `evidence_catalog`. Add `INSIGHT_EVIDENCE_CATALOG_MODE=global|legacy`, default global for new tasks. Keep old states readable only as explicit legacy state.

- [ ] **Step 3: Verify**

Run: `python -m pytest tests/test_insight_evidence_catalog_state.py -q`

Expected: PASS.

### Task 3: Evidence Admission and Facet Routing

**Files:**
- Create: `InsightEngine/utils/evidence_admission.py`
- Modify: `InsightEngine/utils/topic_filter.py`
- Modify: `InsightEngine/utils/query_contract.py`
- Test: `tests/test_insight_evidence_admission.py`

- [ ] **Step 1: Write RED admission tests**

Reject brand-only BGM, reading-location, employee-only and tag-only records for a new-product section. Accept official product announcements and actual product feedback. Enforce explicit date/market constraints when present. Return reason codes rather than a bare boolean. Do not infer China when the user did not specify it.

- [ ] **Step 2: Implement admission decisions**

```python
@dataclass(frozen=True)
class EvidenceAdmissionDecision:
    accepted: bool
    reason_codes: tuple[str, ...]
    matched_facets: tuple[str, ...]
```

Require subject and section-facet evidence. Treat authoritative structured product records as fact evidence even when they lack user-feedback words. Preserve existing source-keyword boundary: generated queries do not make正文 relevant.

- [ ] **Step 3: Verify**

Run: `python -m pytest tests/test_insight_evidence_admission.py tests/test_insight_topic_filter.py -q`

Expected: PASS.

### Task 4: Register Before search_history and Preserve Stable References

**Files:**
- Modify: `InsightEngine/agent.py`
- Modify: `InsightEngine/tools/search.py`
- Modify: `InsightEngine/state/state.py`
- Test: `tests/test_insight_evidence_catalog_agent.py`

- [ ] **Step 1: Write RED agent tests**

Simulate initial search plus two reflections returning the same eight records. Assert search history audit rows do not multiply, catalog contains eight entries, paragraph refs contain eight evidence keys, all repeated registrations return the same S IDs, and a second paragraph reuses the same entries. Verify structured evidence without permanent IDs fails while normal history results may use real source identity.

- [ ] **Step 2: Implement registration boundary**

Run admission after ownership/topic checks and before State mutation. `Research.add_search_results()` becomes idempotent by evidence key. Search records retain the generated query and raw metadata for audit, but prompt/final identity comes only from the catalog.

- [ ] **Step 3: Verify**

Run: `python -m pytest tests/test_insight_evidence_catalog_agent.py -q`

Expected: PASS.

### Task 5: Summary and Reflection Resolve the Catalog

**Files:**
- Modify: `InsightEngine/nodes/summary_node.py`
- Modify: `InsightEngine/agent.py`
- Modify: `InsightEngine/utils/evidence_guard.py`
- Test: `tests/test_insight_global_citation_nodes.py`

- [ ] **Step 1: Write RED node tests**

Assert initial summary receives global citation IDs, reflection additions append only larger IDs, previously cited S IDs never change, visible source limits do not renumber gaps, and paragraph `evidence_refs` remains evidence keys rather than extracted local S IDs.

- [ ] **Step 2: Replace local pack construction**

The Agent resolves the paragraph refs from `State.evidence_catalog` and passes the resulting pack to nodes. Nodes must not rebuild identity from raw source order. Keep `merge_evidence_packs()` outside the production main path.

- [ ] **Step 3: Verify**

Run: `python -m pytest tests/test_insight_global_citation_nodes.py tests/test_insight_evidence_guard.py -q`

Expected: PASS.

### Task 6: One Global Final Evidence Index

**Files:**
- Modify: `InsightEngine/nodes/formatting_node.py`
- Modify: `InsightEngine/agent.py`
- Test: `tests/test_insight_global_evidence_formatting.py`

- [ ] **Step 1: Write RED formatting tests**

Two paragraphs citing one shared source must use the same Sx; the report must contain one evidence-index heading and one entry for that source. Reject unknown/unowned citations, duplicate index IDs, catalog corruption and mode mismatch. Preserve platform, source ID and all permanent evidence IDs in the final index.

- [ ] **Step 2: Implement deterministic final indexing**

Validate each paragraph against catalog-resolved refs, collect citations actually present in final text, and append one sorted global index after all paragraphs. Remove paragraph-local `append_evidence_sources()` from the production path.

- [ ] **Step 3: Verify**

Run: `python -m pytest tests/test_insight_global_evidence_formatting.py -q`

Expected: PASS.

### Task 7: Evidence Completeness and Safe Absence Semantics

**Files:**
- Modify: `InsightEngine/utils/evidence_readiness.py`
- Create: `InsightEngine/utils/evidence_completeness.py`
- Modify: `InsightEngine/agent.py`
- Test: `tests/test_insight_evidence_completeness.py`

- [ ] **Step 1: Write RED coverage tests**

For a product-feedback task, measure product identity, authoritative launch evidence, time, market, product attributes, positive feedback and negative feedback. Missing mandatory fact coverage must never become an affirmative “不存在” claim. Return `covered/partially_covered/not_covered/not_applicable` plus targeted query facets.

- [ ] **Step 2: Implement completeness evaluation**

Run after initial evidence registration and before summary generation. One bounded targeted retrieval may fill missing facets; remaining gaps produce `证据不足，未生成结论。` or an explicit scope limitation. EvidenceGuard remains unchanged in purpose: it verifies written claims, not recall.

- [ ] **Step 3: Verify**

Run: `python -m pytest tests/test_insight_evidence_completeness.py tests/test_insight_evidence_readiness.py -q`

Expected: PASS.

### Task 8: Full Regression and Duplicate Acceptance

**Files:**
- Test: all new Insight tests and existing Insight regression tests

- [ ] **Step 1: Reproduce the Starbucks duplicate shape**

Feed two paragraphs and three rounds with eight identical sources. Assert catalog size eight, stable S1-S8, one global index, and no S9-S24 aliases.

- [ ] **Step 2: Run focused and related suites**

Run: `python -m pytest tests/test_insight_evidence_catalog*.py tests/test_insight_evidence_admission.py tests/test_insight_global_*.py tests/test_insight_evidence_completeness.py tests/test_insight_evidence_guard.py tests/test_insight_evidence_readiness.py tests/test_insight_topic_filter.py tests/test_insight_package_import.py -q`

Expected: PASS.

- [ ] **Step 3: Compile and inspect**

Run: `python -m compileall -q InsightEngine`

Expected: exit code 0.

Run: `rg -n "build_evidence_pack\(.*search_history|append_evidence_sources" InsightEngine/agent.py InsightEngine/nodes`

Expected: no production paragraph-local identity/index path.

