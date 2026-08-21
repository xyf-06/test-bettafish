# InsightEngine 全局证据目录与稳定编号设计

## 目标

为一次 InsightEngine 报告建立唯一的报告级证据目录，使同一原始证据无论出现在哪个段落、初次总结或反思轮次中，始终使用同一个 `Sx`。新任务从 `S1` 重新编号；跨运行审计依靠上游持久化的 `evidence_id` 和平台原始 `source_id`，不把报告内展示编号误当作永久身份。

本设计同时解决以下问题：

- 当前每个段落独立调用 `build_evidence_pack()`，都会从 `S1` 重新编号；
- 同一证据在多个段落重复出现，最终索引会重复或指向不一致；
- `crawl_id`、`evidence_ids` 与最终报告引用之间没有逐项绑定；
- 状态恢复后无法证明已有引用仍指向原始证据；
- 仅按 URL 或截断正文去重可能合并不同证据；
- 全局目录失败后若静默回退旧逻辑，会生成看似有效但不可审计的报告。

## 非目标

- 不迁移或重写已经生成的旧报告；
- 不把 `Sx` 设计为跨任务稳定编号；
- 不根据正文生成伪造的上游 `evidence_id`；
- 不改变 MindSpider 登录、抓取或平台查询语义；
- 不重构与证据身份无关的 InsightEngine 旧代码。

## 方案选择

采用 `State` 持有报告级 `EvidenceCatalog` 的方案。目录在证据进入 `search_history` 时注册身份，摘要、反思、最终格式化和状态恢复都从同一目录解析证据。

未采用的方案：

1. **最终格式化时才合并段落证据**：实现较少，但段落摘要已经写入局部 `Sx`，最终合并后旧引用会失效。
2. **直接把哈希作为报告引用**：天然稳定但可读性差，也不满足报告使用连续 `S1...Sn` 的要求。
3. **用 URL 作为唯一键**：评论可能没有 URL，不同记录也可能共享入口 URL，存在错误合并风险。

## 四层身份模型

| 身份 | 作用域 | 用途 |
| --- | --- | --- |
| `evidence_id` | 上游持久层 | 追溯某次 crawl 证据绑定记录；同一原始内容在不同 crawl 中可以有多个永久 ID |
| `source_id` | 平台原始数据 | 识别平台上的帖子、视频、回答或评论 |
| `evidence_key` | 单次报告目录 | 统一去重身份，由集中且版本化的规则生成 |
| `citation_id` | 单次报告展示 | `S1...Sn`，按首次注册顺序分配，新任务重新编号 |

同一目录条目可以关联多个 `evidence_id`。这些 ID 按首次出现顺序去重保留，不能因为正文重复而只留下一个。`citation_id` 不参与跨运行追溯。

## 组件边界

新增 `InsightEngine/state/evidence_catalog.py`，作为证据身份生成和目录操作的唯一实现位置。其他节点不得自行生成 `evidence_key` 或 `Sx`。

该模块提供：

```python
EvidenceCatalogEntry
EvidenceCatalog.register(raw_evidence) -> EvidenceRegistration
EvidenceCatalog.resolve(evidence_refs, max_sources=None) -> EvidencePack
EvidenceCatalog.to_evidence_pack(evidence_refs=None) -> EvidencePack
EvidenceCatalog.to_dict()
EvidenceCatalog.from_dict(data)
normalize_evidence_text(value)
canonicalize_evidence_url(value)
build_evidence_key(raw_evidence)
```

`EvidenceRegistration` 返回 `evidence_key`、`citation_id` 和 `reused`，调用方不再依赖列表下标拼接 `[S{index}]`。

### EvidenceCatalogEntry

目录条目至少保存：

```text
evidence_key
citation_id
platform
source_table
content_type
source_id
canonical_url
title
content
author
published_date
evidence_ids[]
first_seen_order
```

`source_keyword`、相关度和互动数可以作为来源元数据保存，但不参与证据身份，也不能作为正文相关性的替代条件。互动数和相关度具有可变性，不参与冲突判定。

### State 与段落状态

`State` 新增：

```python
evidence_schema_version: int = 2
evidence_catalog_mode: str = "global"
evidence_catalog: EvidenceCatalog
```

`Research` 新增 `evidence_refs: List[str]`，内容为 `evidence_key`，按该段落首次使用顺序去重。保存 `evidence_key` 而不是局部下标，保证状态恢复后可以重新解析到原条目。

`Search` 新增：

```python
evidence_id: str
source_id: str
evidence_key: str
citation_id: str
```

`Search` 保留原始字段用于审计，但摘要和最终格式化必须通过 `State.evidence_catalog` 解析，不能重新从 `search_history` 顺序编号。现有 `State.evidence_ids` 改为目录中全部非空 `evidence_ids` 的有序去重投影，避免形成第二套真相来源。

## 身份生成与去重

所有文本归一化统一使用 `evidence-key-v1` 规则：

- Unicode NFKC；
- 删除零宽字符；
- 首尾去空白并把连续空白合并为一个空格；
- 保留标点、大小写和语义字符，不执行“只保留字母数字”式清洗；
- 平台、表名和内容类型使用受控的小写别名映射。

URL 规范化只执行可证明不改变资源身份的操作：

- scheme 和 host 小写；
- 删除默认端口和 fragment；
- 规范化空路径；
- 对 query 参数稳定排序；
- 仅删除明确列入白名单的跟踪参数，例如 `utm_*`、`spm`；
- 保留内容 ID、分页、评论定位等业务参数。

优先使用可靠原始 ID：

```text
platform + source_table + content_type + source_id
```

缺少可靠 `source_id` 时使用内容指纹：

```text
platform + source_table + content_type
+ canonical_url
+ normalized_title
+ normalized_content
+ normalized_author
+ normalized_published_date
```

最后计算：

```text
sha256("evidence-key-v1\0" + canonical_fields)
```

URL 不能单独成为去重键。没有 `source_id`，且 URL、标题、正文均为空的记录无可靠身份，必须拒绝注册。

## 注册与冲突规则

目录由单一的顺序协调路径修改。当前报告按段落顺序、每段 `search_history` 插入顺序注册，不允许多个节点并发分配 `Sx`。

注册新 `evidence_key` 时：

1. 分配 `S{len(entries) + 1}`；
2. 写入完整目录条目；
3. 记录结构化 `allocated` 事件；
4. 将引用加入当前段落的 `evidence_refs`。

注册已有 `evidence_key` 时：

1. 复用已有 `citation_id`；
2. 把新的非空 `evidence_id` 加入条目的有序去重列表；
3. 不重复加入段落引用；
4. 记录结构化 `reused` 事件。

以下情况属于身份冲突并失败关闭：

- 同一个非空 `evidence_id` 被映射到两个不同 `evidence_key`；
- 同一 `platform/source_table/content_type/source_id` 出现实质不同的证据快照；
- 已存在字段与新记录对应字段都非空，且规范化后的 URL、标题、正文、作者或发布日期不一致；
- 恢复状态时 `citation_id` 重复、编号非法、索引映射不一致或证据键校验失败。

已有字段为空而新记录非空时允许补全；两者相同则允许复用。发生冲突时记录不含完整正文的 `conflict` 结构化日志，然后抛出 `EvidenceCatalogError`。不得选择“较长正文”，不得覆盖旧值，也不得回退局部编号。

## 数据流

### 新任务初始化

1. 任务启动时读取 `INSIGHT_EVIDENCE_CATALOG_MODE=global|legacy`；
2. 未设置时，新任务默认 `global`；
3. 创建空目录并把模式和 schema 版本写入 `State`；
4. 同一任务后续保存和恢复始终使用已持久化模式。

### 初次搜索与结构化 MCP 输入

证据通过主题过滤和所有权校验后、写入 `search_history` 前，先调用 `EvidenceCatalog.register()`。注册结果写入 `Search`，并把 `evidence_key` 加入当前 `Research.evidence_refs`。

结构化 MCP 路径必须继续验证 `job_id`、`crawl_id`、`contract_id`、`source_id`、`source_url` 和真实 `evidence_id`。缺少永久 `evidence_id` 时失败关闭。普通非结构化历史检索可以没有 `evidence_id`，但必须尽量从数据库查询结果带出真实 `source_id`；该路径只能依靠原始来源身份追溯，不得伪造 crawl 证据 ID。

### 摘要与反思

摘要节点接收当前段落的 `evidence_refs`，通过全局目录解析 `EvidencePack`。`EvidenceSource.source_id` 继续向提示词暴露全局 `citation_id`，以保持现有 prompt 合同。

反思新增证据先注册，再构建新的段落证据包。已经分配的编号永不变化，新证据只追加更大的编号。提示词来源数量上限只限制本次发送给模型的条目，不得重新编号，因此单个段落的可见编号可以不连续。

### 最终格式化

最终格式化执行以下顺序：

1. 按各段 `evidence_refs` 解析证据并校验段落引用；
2. 禁止段落引用不属于该段的目录条目；
3. 收集最终正文实际引用的 `citation_id`；
4. 按全局编号升序生成一次证据索引；
5. 每个索引项保留平台、标题、URL、`source_id` 和全部永久 `evidence_ids`；
6. 校验正文所有 `[Sx]` 都存在于索引，且索引没有重复 `Sx`；
7. 校验通过后才写入 `state.final_report` 并保存报告。

段落节点不再追加局部证据索引。现有 `merge_evidence_packs()` 不再进入最终报告主路径；若保留，只能作为不分配身份的兼容辅助函数。

## 状态序列化与恢复

`EvidenceCatalog.to_dict()/from_dict()` 是目录唯一序列化入口。派生索引（按 `evidence_key`、`evidence_id`、原始 source identity 查询）不重复持久化，恢复时从条目列表重建并完整校验。

恢复规则：

- schema v2 且模式为 `global`：加载原目录，保留已有 `Sx`，下一条证据从最大编号加一；
- 没有证据 schema 的旧 state：识别为 `legacy`，不能自动猜测或迁移局部 `Sx`；
- 旧 state 只能显式以 legacy 模式恢复，或者重新运行生成新报告；
- 已完成旧报告保持只读，不重写证据编号；
- 持久化模式与本次请求模式不一致时拒绝恢复，禁止运行中切换；
- global 模式任一步失败都直接失败关闭，不能自动回退 legacy。

异步 MCP 当前通过任务参数启动 Insight 并轮询报告文件，不反序列化完整 `State`，因此本设计不要求修改 `bettafish_async_jobs.py`、`crawl_contracts.py`、`bettafish_mcp.py` 或流式 HTTP 请求 schema。若实现检查发现任一边界实际传递完整 State，则必须同步增加 `evidence_schema_version`、`evidence_catalog_mode` 和 `evidence_catalog`，并添加多端 schema 一致性测试，不能只改一端。

## 配置与灰度

新增：

```text
INSIGHT_EVIDENCE_CATALOG_MODE=global|legacy
```

- 新任务默认 `global`；
- `legacy` 只用于恢复旧任务或紧急回滚新任务；
- 模式在任务创建时写入 State，之后不可改变；
- global 失败不得自动回退 legacy；
- 回滚只影响尚未创建的任务，不能改变已经持久化的 global 任务。

## 可观测性

每次注册输出结构化事件，至少包含：

```text
event=allocated|reused|conflict
job_id
crawl_id
evidence_schema_version
evidence_catalog_mode
evidence_key
citation_id
evidence_id_count
entry_count
```

日志不输出完整正文。报告完成时记录目录条目数、去重次数、最终引用数、永久 ID 数和冲突数。State 持久化 `first_seen_order` 与 `evidence_ids`，日志只用于观测，不作为恢复依据。

## 错误处理

- 无可靠身份：`EvidenceCatalogError(INVALID_EVIDENCE_IDENTITY)`；
- source identity 或永久 ID 冲突：`EvidenceCatalogError(EVIDENCE_IDENTITY_CONFLICT)`；
- 目录损坏或恢复校验失败：`EvidenceCatalogError(EVIDENCE_CATALOG_CORRUPT)`；
- global/legacy 模式不匹配：`EvidenceCatalogError(EVIDENCE_CATALOG_MODE_MISMATCH)`；
- 段落引用无法解析：沿用或细化 `EvidenceGuardError`；
- 结构化 MCP 证据缺少永久 ID：沿用 `EVIDENCE_LINK_FAILED`。

所有错误都在写报告和标记任务完成前抛出。错误路径不得生成只有标题或证据索引的报告。

## 测试策略

实现必须使用 TDD，先增加失败测试，再修改生产代码。

### 单元测试

1. 相同原始证据重复注册始终返回同一 `S1`；
2. 两条不同证据按首次注册顺序获得 `S1`、`S2`；
3. 同一证据出现在两个段落时只生成一个目录条目；
4. 重复记录的多个永久 `evidence_id` 全部按序保留且不重复；
5. 新 State 从 `S1` 重新编号；
6. State 序列化、恢复后编号不变，新证据继续追加；
7. NFKC、零宽字符、空白和 URL 跟踪参数规范化结果稳定；
8. 共享 URL 但正文或 source identity 不同的记录不会错误合并；
9. 同一 source identity 的实质冲突失败关闭；
10. 同一永久 `evidence_id` 指向不同证据键时失败关闭；
11. prompt 截断或来源数量上限不会触发重新编号；
12. 损坏目录和模式不匹配无法恢复。

### 节点与集成测试

1. 初次摘要和反思摘要复用报告级编号；
2. 反思新增证据只追加编号，不改变已有摘要引用；
3. 最终报告只出现一次全局证据索引；
4. 正文所有 `[Sx]` 均能解析到同一索引条目；
5. 段落不能引用不在自身 `evidence_refs` 中的证据；
6. 结构化 MCP 报告保留 `crawl_id` 与目录内全部 `evidence_ids`；
7. 结构化证据缺少永久 ID 时不生成报告；
8. legacy state 不被自动迁移，global 失败不回退；
9. 普通历史检索能带出真实 `source_id`，但不会伪造 `evidence_id`；
10. 现有空摘要、主题过滤、实时查询、结构化证据和上下文长度测试保持通过。

## 预计修改范围

主要修改：

- `InsightEngine/state/evidence_catalog.py`（新增）；
- `InsightEngine/state/state.py`；
- `InsightEngine/state/__init__.py`；
- `InsightEngine/utils/evidence_guard.py`；
- `InsightEngine/nodes/summary_node.py`；
- `InsightEngine/nodes/formatting_node.py`；
- `InsightEngine/agent.py`；
- `InsightEngine/tools/search.py`（仅补齐原始 `source_id` 传递）；
- `InsightEngine/utils/config.py`；
- Insight 相关测试。

`InsightEngine/agent_old.py` 是归档实现，不进入修改范围。MCP 多端文件只有在实现检查确认其跨进程 schema 实际承载完整 State 时才修改；不能为了“可能需要”而无条件扩大协议变更。

## 验收标准

- 同一报告内同一原始证据始终使用同一个 `Sx`；
- 新任务独立从 `S1` 编号，恢复任务保留旧编号；
- 重复证据只生成一个索引项，并保留全部真实永久 `evidence_id`；
- 最终报告只有一个全局证据索引，正文引用无悬空、无歧义；
- 身份冲突、目录损坏、模式不匹配和结构化证据缺 ID 均失败关闭；
- global 模式不会静默回退 legacy；
- 旧 state 和旧报告不会被自动错误迁移；
- 全部相关测试、完整 Insight 测试、Python 编译和 `git diff --check` 通过。
