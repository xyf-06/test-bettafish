# Xiaomi Auto Brand Research Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce an evidence-audited Chinese report on Xiaomi Auto's functions, shortcomings, and public feedback from 2025-08-14 through 2026-08-14, using official Xiaomi Auto sources for product facts and an Insight Engine-triggered MindSpider run for public-opinion evidence.

**Architecture:** Run two independent evidence streams and merge them only after validation. The official stream records version-scoped product facts from Xiaomi Auto pages; the public-opinion stream runs the existing BettaFish Insight MCP engine, which actively triggers MindSpider on five configured platforms, then extracts only traceable records from that run. A deterministic evidence ledger and conclusion-to-evidence audit gate sit between raw collection and the final Markdown report.

**Tech Stack:** Codex in-app browser, BettaFish MCP tools, InsightEngine, MindSpider/MediaCrawler, JSON, Markdown, PowerShell validation, Git.

---

## File Structure

- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/run_manifest.json` - immutable scope, run identity, timestamps, MCP root, platform configuration, and artifact paths.
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/official_sources.json` - official product facts and their source metadata.
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/mindspider_run.json` - Insight job identity, query, status history, report/state paths, and per-platform collection outcomes.
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/public_evidence.json` - deduplicated, in-window, topic-relevant posts and comments from the actual MindSpider run.
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/conclusion_evidence_index.json` - every proposed conclusion and the evidence IDs that support it.
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/evidence_audit.json` - machine-checkable audit results and exclusion reasons.
- Create: `final_reports/xiaomi-auto-brand-functions-and-feedback-2025-08-14_2026-08-14.md` - final user-facing Chinese report.

The configured `mcp__bettafish` server runs from `E:\BETTAFISH_SSH_4090_RTC`, while this plan and the curated deliverables live in `E:\BETTAFISH_SSH_4090_RTC\.worktrees\structured-crawl-mcp`. MCP-generated raw reports remain read-only inputs and must never be confused with the curated deliverables above.

### Task 1: Freeze Scope And Verify Runtime

**Files:**
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/run_manifest.json`

- [ ] **Step 1: Confirm the configured BettaFish MCP root and engines**

Call `mcp__bettafish__project_overview({})`.

Expected: `project_root` is `E:\BETTAFISH_SSH_4090_RTC`, and both `insight` and `mindspider` are `true`. Stop before collection if either engine is unavailable.

- [ ] **Step 2: Record only non-secret runtime settings from the worktree**

Run:

```powershell
$names = @('ENABLE_REALTIME_MINDS','REALTIME_MINDS_SPIDER_PLATFORMS','REALTIME_MINDS_MAX_NOTES_PER_PLATFORM','REALTIME_MINDS_TIMEOUT_SEC','REALTIME_MINDS_ALLOW_INTERACTIVE_LOGIN')
$content = Get-Content '.env'
foreach ($name in $names) {
    $line = $content | Where-Object { $_ -match ('^\s*' + [regex]::Escape($name) + '\s*=') } | Select-Object -First 1
    if ($line) { "$name=" + (($line -split '=', 2)[1].Trim()) } else { "$name=not_set" }
}
```

Expected: realtime collection is enabled; the platform list is `wb,zhihu,bili,xhs,dy`; no API key, cookie, password, or token is printed. An unset variable is recorded as `not_set`.

- [ ] **Step 3: Create the run manifest**

Use `apply_patch` to create valid UTF-8 JSON with this exact schema and resolved values:

```json
{
  "research_id": "xiaomi-auto-2025-08-14_2026-08-14",
  "topic": "小米汽车品牌整体",
  "models": ["SU7", "SU7 Ultra", "YU7"],
  "window_start": "2025-08-14",
  "window_end": "2026-08-14",
  "official_source_policy": "xiaomi_auto_official_only",
  "public_source_policy": "this_mindspider_run_only",
  "mcp_project_root": "E:/BETTAFISH_SSH_4090_RTC",
  "curated_output_root": "reports/xiaomi-auto-2025-08-14_2026-08-14",
  "platforms": ["wb", "zhihu", "bili", "xhs", "dy"],
  "max_notes_per_platform": 10,
  "created_at": "the ISO-8601 timestamp captured at manifest creation",
  "status": "initialized"
}
```

Replace the descriptive `created_at` value with the actual creation timestamp before saving; the descriptive text is not valid run data.

- [ ] **Step 4: Validate the manifest**

Run:

```powershell
$m = Get-Content -Raw -Encoding utf8 'reports/xiaomi-auto-2025-08-14_2026-08-14/run_manifest.json' | ConvertFrom-Json
if ($m.window_start -ne '2025-08-14' -or $m.window_end -ne '2026-08-14') { throw 'Scope mismatch' }
if (($m.platforms -join ',') -ne 'wb,zhihu,bili,xhs,dy') { throw 'Platform mismatch' }
'manifest-valid'
```

Expected: `manifest-valid`.

### Task 2: Build The Official Feature Ledger

**Files:**
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/official_sources.json`

- [ ] **Step 1: Invoke the browser skill and open official Xiaomi Auto properties**

Use `browser:control-in-app-browser` and restrict accepted fact sources to Xiaomi-controlled domains/pages. Search separately for SU7, SU7 Ultra, and YU7 official product/configuration pages and official announcements. Record the final URL after redirects, page title, page publication date when visible, and access date `2026-08-14`.

Expected: at least one accessible official source per core model. If a model has no accessible official source, record that model as `insufficient_official_evidence` and do not source its facts from media summaries.

- [ ] **Step 2: Capture version-scoped facts in six categories**

For each official page, inspect only visible page text or official downloadable material. Capture facts for `智能座舱`, `辅助驾驶`, `动力与操控`, `补能与续航`, `安全`, and `舒适与便利`. Do not infer availability across trims; keep official qualifiers such as standard, optional, limited to a trim, software-version dependent, or announced but not delivered.

Expected: every captured fact has a model, version scope, verbatim supporting excerpt, and official URL.

- [ ] **Step 3: Write the official evidence ledger**

Use `apply_patch` to write an array of records with this exact shape:

```json
{
  "evidence_id": "OFF-001",
  "model": "SU7|SU7 Ultra|YU7",
  "version_scope": "the exact official trim/version wording",
  "category": "智能座舱|辅助驾驶|动力与操控|补能与续航|安全|舒适与便利",
  "fact": "a conservative Chinese restatement of the official claim",
  "source_excerpt": "verbatim official supporting text",
  "source_title": "official page title",
  "source_url": "final official URL",
  "published_at": "ISO date or null",
  "accessed_at": "2026-08-14",
  "status": "accepted"
}
```

Use sequential unique IDs. Set `status` to `rejected` with an `exclusion_reason` instead of `accepted` when the page is not official, the excerpt does not support the fact, or the model/version cannot be established.

- [ ] **Step 4: Validate official evidence completeness**

Run:

```powershell
$rows = @(Get-Content -Raw -Encoding utf8 'reports/xiaomi-auto-2025-08-14_2026-08-14/official_sources.json' | ConvertFrom-Json)
$accepted = @($rows | Where-Object status -eq 'accepted')
if (-not $accepted) { throw 'No accepted official evidence' }
if (@($accepted.evidence_id | Sort-Object -Unique).Count -ne $accepted.Count) { throw 'Duplicate official evidence IDs' }
$missing = @($accepted | Where-Object { -not $_.model -or -not $_.version_scope -or -not $_.fact -or -not $_.source_excerpt -or -not $_.source_url })
if ($missing.Count) { throw "Incomplete official records: $($missing.Count)" }
$accepted | Group-Object model | Select-Object Name,Count
```

Expected: unique complete records and a nonzero count for each model not explicitly marked `insufficient_official_evidence`.

### Task 3: Run Insight Engine With Active MindSpider Prefetch

**Files:**
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/mindspider_run.json`

- [ ] **Step 1: Start one bounded Insight job**

Call `mcp__bettafish__run_engine` with:

```json
{
  "engine": "insight",
  "save_report": true,
  "timeout_sec": 3600,
  "query": "研究主题仅限小米汽车品牌整体，覆盖 SU7、SU7 Ultra、YU7。只分析公开发布时间在 2025-08-14 至 2026-08-14（含首尾日期）的大众反馈。请在研究前主动调用 MindSpider，从微博、知乎、B站、小红书、抖音采集帖子及关联评论；不得用历史库旧内容填补本轮采集空缺。分析正面体验、中性争议和不足，并区分品牌共性、车型差异、软件成熟度、质量问题、服务与交付问题。每项结论必须引用本次 search_history 原始证据；没有证据则写无法判断，不得推断原因、比例或总体民意。"
}
```

Expected: an asynchronous `job_id` and initial status without waiting for completion.

- [ ] **Step 2: Poll to a terminal state without launching another job**

Store the returned identifier in a local `jobId` variable, then call `mcp__bettafish__get_job_status({"job_id": jobId, "include_logs": true, "log_chars": 12000})` repeatedly, no faster than once per 30 seconds, until `completed`, `failed`, or `timed_out`.

Expected during execution: status detail or logs include `mindspider_realtime_prefetch`. If the job requests visible interactive login, allow the user to complete it; do not bypass platform controls.

- [ ] **Step 3: Record run identity and platform outcomes**

Use the terminal job payload and logs to write `mindspider_run.json` with:

```json
{
  "job_id": "the value stored in jobId",
  "engine": "insight",
  "query": "the exact query submitted in Step 1",
  "started_at": "the observed job start timestamp",
  "finished_at": "the observed terminal timestamp, or null when the job did not finish",
  "terminal_status": "completed|failed|timed_out",
  "mindspider_prefetch_observed": true,
  "report_path": "the report path returned by MCP, or null",
  "state_path": "the state path matched to jobId, or null",
  "platform_results": {
    "wb": {"status": "actual outcome", "content_count": 0, "comment_count": 0, "error": null},
    "zhihu": {"status": "actual outcome", "content_count": 0, "comment_count": 0, "error": null},
    "bili": {"status": "actual outcome", "content_count": 0, "comment_count": 0, "error": null},
    "xhs": {"status": "actual outcome", "content_count": 0, "comment_count": 0, "error": null},
    "dy": {"status": "actual outcome", "content_count": 0, "comment_count": 0, "error": null}
  }
}
```

Replace all example counts and outcomes with observed values. When a field is unavailable, use `null` and explain it in `error`; never manufacture zero.

- [ ] **Step 4: Apply the no-evidence stop rule**

If the run never shows `mindspider_realtime_prefetch`, all platforms fail, or the resulting state contains no `search_history`, set `mindspider_prefetch_observed` or an `evidence_available` field to `false`. Skip public-opinion conclusions and continue only with the official feature report plus the collection failure disclosure.

Expected: no fallback to a pre-existing report or unbound historical evidence.

### Task 4: Extract And Filter Public Evidence

**Files:**
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/public_evidence.json`

- [ ] **Step 1: Locate only the artifacts bound to the returned job**

Use `mcp__bettafish__get_job_status` for the exact `job_id`, then `mcp__bettafish__read_report` for its reported report path. Use `mcp__bettafish__list_reports` only to locate the state JSON whose timestamp and query match this job; verify the state query equals the submitted query before reading it.

Expected: one job-bound report and, when intermediate states are enabled, one matching state document. Do not select `latest=true` as evidence of identity.

- [ ] **Step 2: Extract raw `search_history` evidence**

Read the matched state using `mcp__bettafish__read_report` with a sufficient `max_chars` value. Extract each evidence source's title, content, URL, source keyword, platform, content type, and available timestamps.

Expected: all public records come from this job's state. If truncation prevents complete extraction, increase `max_chars`; do not reconstruct omitted text.

- [ ] **Step 3: Enforce date, topic, provenance, and deduplication rules**

Accept a record only when it has a traceable URL, relates to Xiaomi Auto or one named model, and has a public content date between the inclusive bounds. Reject records that are outside the window, are unrelated to Xiaomi Auto, are marketing-only, duplicate the same source URL/content, or lack a verifiable public date. Treat comments as associated evidence only when their parent content is accepted and the comment itself is in-window when a comment date exists.

Expected: every rejected record has exactly one primary `exclusion_reason`; collection time is never substituted for public content time.

- [ ] **Step 4: Write the public evidence ledger**

Use sequential IDs and this shape:

```json
{
  "evidence_id": "PUB-001",
  "job_id": "the exact value stored in jobId",
  "platform": "wb|zhihu|bili|xhs|dy",
  "content_type": "content|comment",
  "parent_evidence_id": null,
  "model_scope": ["brand|SU7|SU7 Ultra|YU7"],
  "published_at": "ISO timestamp",
  "title": "source title",
  "excerpt": "verbatim evidence excerpt",
  "source_url": "original source URL",
  "sentiment": "positive|neutral|negative",
  "themes": ["one or more evidence-grounded themes"],
  "status": "accepted|rejected",
  "exclusion_reason": null
}
```

Do not paraphrase inside `excerpt`. A rejected record retains its observed metadata and reason but is excluded from conclusions.

- [ ] **Step 5: Validate public evidence**

Run:

```powershell
$rows = @(Get-Content -Raw -Encoding utf8 'reports/xiaomi-auto-2025-08-14_2026-08-14/public_evidence.json' | ConvertFrom-Json)
$accepted = @($rows | Where-Object status -eq 'accepted')
$badDate = @($accepted | Where-Object { [datetime]$_.published_at -lt [datetime]'2025-08-14' -or [datetime]$_.published_at -ge [datetime]'2026-08-15' })
$missing = @($accepted | Where-Object { -not $_.evidence_id -or -not $_.job_id -or -not $_.platform -or -not $_.published_at -or -not $_.excerpt -or -not $_.source_url })
$dupes = @($accepted | Group-Object source_url | Where-Object Count -gt 1)
if ($badDate.Count -or $missing.Count -or $dupes.Count) { throw "Public evidence invalid: dates=$($badDate.Count), missing=$($missing.Count), duplicates=$($dupes.Count)" }
$accepted | Group-Object platform | Select-Object Name,Count
```

Expected: no invalid accepted records and a disclosed count per successful platform. Zero accepted records triggers the official-only report path.

### Task 5: Build And Enforce The Conclusion-Evidence Gate

**Files:**
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/conclusion_evidence_index.json`
- Create: `reports/xiaomi-auto-2025-08-14_2026-08-14/evidence_audit.json`

- [ ] **Step 1: Draft conclusions as indexed records before prose**

Create records with this exact shape:

```json
{
  "conclusion_id": "CON-001",
  "section": "官方功能|正面反馈|中性争议|不足|车型差异",
  "claim": "one conservative Chinese conclusion",
  "scope": "brand|SU7|SU7 Ultra|YU7|specific version",
  "strength": "fact|repeated|case|insufficient",
  "evidence_ids": ["OFF-001"],
  "independent_authors": null,
  "platform_count": null,
  "status": "accepted|rejected",
  "rejection_reason": null
}
```

Official functionality claims cite only `OFF-*`. Public experience claims cite only `PUB-*`. A comparison sentence may cite both types but must not let a public record establish configuration availability.

- [ ] **Step 2: Enforce claim-strength rules**

Set public conclusions to `repeated` only when supported by at least two independent authors or by accepted evidence from at least two platforms. A single-source observation is `case` and must be written as an individual report, never “普遍”“多数”“高频” or “大众认为”. Unsupported claims are `insufficient` and rejected from final prose.

- [ ] **Step 3: Run the cross-reference audit**

Run:

```powershell
$official = @(Get-Content -Raw -Encoding utf8 'reports/xiaomi-auto-2025-08-14_2026-08-14/official_sources.json' | ConvertFrom-Json)
$public = @(Get-Content -Raw -Encoding utf8 'reports/xiaomi-auto-2025-08-14_2026-08-14/public_evidence.json' | ConvertFrom-Json)
$claims = @(Get-Content -Raw -Encoding utf8 'reports/xiaomi-auto-2025-08-14_2026-08-14/conclusion_evidence_index.json' | ConvertFrom-Json)
$validIds = @($official + $public | Where-Object status -eq 'accepted' | ForEach-Object evidence_id)
$broken = @($claims | Where-Object status -eq 'accepted' | Where-Object { @($_.evidence_ids | Where-Object { $_ -notin $validIds }).Count -gt 0 -or @($_.evidence_ids).Count -eq 0 })
$overstated = @($claims | Where-Object { $_.status -eq 'accepted' -and $_.strength -eq 'repeated' -and [int]$_.independent_authors -lt 2 -and [int]$_.platform_count -lt 2 })
if ($broken.Count -or $overstated.Count) { throw "Evidence audit failed: broken=$($broken.Count), overstated=$($overstated.Count)" }
'conclusion-index-valid'
```

Expected: `conclusion-index-valid`.

- [ ] **Step 4: Write the audit artifact**

Record total, accepted, and rejected counts for official evidence, public evidence, and conclusions; platform outcomes; exclusion reasons; broken-reference count; overstated-claim count; and an overall `passed` boolean. `passed` may be true with partial platform failure only if the final scope disclosure names the failure and no claim implies full-platform coverage.

### Task 6: Write And Verify The Final Report

**Files:**
- Create: `final_reports/xiaomi-auto-brand-functions-and-feedback-2025-08-14_2026-08-14.md`

- [ ] **Step 1: Generate prose only from accepted conclusion records**

Write the report in Chinese with these sections: 执行摘要, 官方功能矩阵, 大众正面反馈, 中性争议, 不足分析, 品牌共性与车型差异, 证据局限, 结论—证据索引. Append evidence IDs to every factual sentence or paragraph, for example `[OFF-003]`, `[PUB-012]`, or `[OFF-003; PUB-012]`.

Expected: no claim appears in prose unless it has an accepted `CON-*` record and valid evidence references.

- [ ] **Step 2: Disclose collection outcomes and sample boundaries**

State the exact observation window, accepted evidence counts by platform, failed or empty platforms, per-platform cap, deduplication rule, and that the sample is not representative of all Chinese consumers. Do not use “全网口碑” or publish a precise approval rate unless the audit contains a defensible denominator and sampling method.

- [ ] **Step 3: Perform literal citation coverage checks**

Run:

```powershell
$report = Get-Content -Raw -Encoding utf8 'final_reports/xiaomi-auto-brand-functions-and-feedback-2025-08-14_2026-08-14.md'
if ([regex]::IsMatch($report, ('T' + 'BD|TO' + 'DO|待补充|全网好评率'))) { throw 'Placeholder or prohibited metric found' }
$required = @('2025-08-14','2026-08-14','SU7','SU7 Ultra','YU7','结论—证据索引','证据局限')
$missing = @($required | Where-Object { -not $report.Contains($_) })
if ($missing.Count) { throw ('Missing report elements: ' + ($missing -join ', ')) }
$claims = @(Get-Content -Raw -Encoding utf8 'reports/xiaomi-auto-2025-08-14_2026-08-14/conclusion_evidence_index.json' | ConvertFrom-Json)
$acceptedIds = @($claims | Where-Object status -eq 'accepted' | ForEach-Object conclusion_id)
"report-structure-valid; accepted-conclusions=$($acceptedIds.Count)"
```

Expected: `report-structure-valid` and a nonzero accepted conclusion count.

- [ ] **Step 4: Manually sample every key conclusion, not just a subset**

For each conclusion in the executive summary and shortcomings section, follow its `CON-*` record to every cited `OFF-*` or `PUB-*` record, compare the report wording with the source excerpt, and open the original URL when accessible. Reject or narrow any wording that adds a cause, prevalence, model scope, date, or configuration detail absent from the evidence.

Expected: all key conclusions pass direct reverse lookup. Any unverified claim is removed rather than softened into unsupported prose.

- [ ] **Step 5: Run final repository checks**

Run:

```powershell
git diff --check -- 'reports/xiaomi-auto-2025-08-14_2026-08-14' 'final_reports/xiaomi-auto-brand-functions-and-feedback-2025-08-14_2026-08-14.md'
git status --short -- 'reports/xiaomi-auto-2025-08-14_2026-08-14' 'final_reports/xiaomi-auto-brand-functions-and-feedback-2025-08-14_2026-08-14.md'
```

Expected: no whitespace errors; exactly the new research artifacts are listed.

- [ ] **Step 6: Commit the audited research artifacts**

```powershell
git add -- 'reports/xiaomi-auto-2025-08-14_2026-08-14' 'final_reports/xiaomi-auto-brand-functions-and-feedback-2025-08-14_2026-08-14.md'
git diff --cached --check
git commit -m "docs: report xiaomi auto functions and feedback"
```

Expected: one commit containing only the run manifest, evidence ledgers, audit, conclusion index, and final report. Raw MCP job files and unrelated working-tree changes remain unstaged.
