# EvidenceGuard 严格证据校验与段落级降级设计报告

日期：2026-08-24
状态：设计已确认，待实施计划

## 文档关系

本文统一并细化以下既有设计：

- `2026-08-21-global-evidence-catalog-design.md`；
- `2026-08-21-evidence-guard-graceful-degradation-design.md`；
- `2026-08-24-first-summary-evidence-guard-regeneration-design.md`；
- `2026-08-24-insight-evidence-content-contract-design.md`。

全局目录、段落降级、完整校验证据和最终格式化如与旧设计存在差异，以本文为准。首次摘要有限重生成、LLM 网络重试分类和上游完整正文传递继续遵循已经实现的既有设计。

## 1. 执行摘要

当前 EvidenceGuard 已能拒绝无引用、引用不存在、数字不匹配和部分文本不相关的总结，首次摘要也已支持有限纠错重生成。但是，当前主流程仍存在四类关键缺口：

1. `Sx` 在每次构建 `EvidencePack` 时从 `S1` 重新分配，无法保证同一报告内的稳定身份；
2. 语义支持仍可能由短文本包含或较低的中文二元词重合触发，无法可靠识别新增极性、量词、最高级和聚合结论；
3. EvidenceGuard 失败最终仍会中断整份报告，尚未实现段落级 `evidence_insufficient` 降级；
4. 上游已经传递完整标题和正文，但当前 `build_evidence_pack()` 会截断正文，并让提示词和确定性校验共用同一份截断数据，完整原始证据尚未成为最终校验的唯一事实来源。

本设计采用“严格确定性核心 + 报告级全局证据目录 + 显式段落降级”。有证据的段落正常发布；证据不足的段落只能输出固定提示 `证据不足，未生成结论。`。任何被 EvidenceGuard 拒绝的模型文本均不得进入状态或最终报告。

首版不启用 NLI 或 LLM 自证，不通过降低阈值换取召回率。合理但规则无法确认的跨文本推导将被删除、保守重写，或使当前段落降级。

## 2. 目标

- 同一报告内同一原始证据始终复用同一个 `Sx`；
- 新任务从 `S1` 开始，恢复任务保留原编号；
- 跨任务审计通过永久 `evidence_id` 和平台 `source_id` 完成；
- LLM 调用前识别证据只能支持的结论范围；
- 严格校验主体、谓词、数字、极性、否定、量词、最高级、因果和聚合范围；
- 保留合规段落，将证据不足段落显式降级；
- 最终报告只生成一个全局证据索引，且不存在悬空、越权或歧义引用；
- 规则版本、拒绝原因和降级过程可审计；
- 保持完整正文传递、首次摘要受控重生成和有限网络重试等现有能力。

## 3. 非目标

- 不把抓取到的便利样本自动推断为总体大众意见；
- 不自动给无依据文本补写引用；
- 不让生成报告的同一个模型判断自己的结论是否真实；
- 不允许生产环境临时调低证据阈值；
- 不迁移或重写已经生成的旧报告；
- 不改变 MindSpider 的登录、采集或平台请求语义；
- 不把 `source_keyword`、报告计划或段落标题拼入证据正文；
- 不无条件修改 MCP 请求 schema。

## 4. 当前实现审计

### 4.1 已经实现

- `QueryResult` 已分别保留 `title` 和 `content`；
- 初始摘要和反思摘要已经接收完整正文，而不是复制标题；
- `source_keyword` 作为检索溯源元数据保存，不再作为证据正文；
- 首次摘要最多额外纠错重生成两次，相同错误指纹会提前停止；
- 反思摘要校验失败时会保留上一版已经通过校验的摘要；
- 最终格式化是确定性代码，不再次调用 LLM；
- LLM 永久性 4xx 与可重试网络失败已经分开处理。

### 4.2 尚未实现

- 报告级 `EvidenceCatalog`；
- `summary_status = pending | grounded | evidence_insufficient`；
- LLM 前的 `EvidenceReadiness`；
- 极性、量词、聚合范围和结论类型校验；
- 最终全局索引与引用一致性审计；
- EvidenceGuard 失败后的段落级降级；
- 完整校验证据与提示词裁剪视图的分离。

### 4.3 完整正文链路的剩余缺口

上游数据库到 Agent 的完整正文传递已经实现，但 `build_evidence_pack()` 默认把正文截断到 1200 字，并将截断结果同时用于模型提示词与 `enforce_grounded_text()`。因此，上游修复解决了“只有标题”的问题，却还没有保证校验器始终面对永久完整正文。

本次必须拆分两种证据视图：

- `CanonicalEvidence`：在目录和确定性校验中保存、使用完整原始正文；
- `PromptEvidenceView`：只为 LLM 构造受 token 预算限制的安全片段，不改变永久证据，也不参与身份计算。

提示词视图的截断标记不能写入永久正文。最终校验必须针对 `CanonicalEvidence`，不能针对提示词副本。

## 5. 总体架构

```text
MediaCrawler 数据库完整记录
    -> 主题过滤与来源归属校验
    -> EvidenceCatalog.register()
    -> Search / Research 保存稳定引用
    -> EvidenceReadiness.evaluate()
    -> PromptEvidenceView 构造
    -> LLM 生成或直接降级
    -> EvidenceGuard 原子结论校验（使用 CanonicalEvidence）
    -> grounded / evidence_insufficient
    -> FinalEvidenceAuditor
    -> 正文 + 单一全局证据索引
    -> 保存报告
```

主题过滤必须在证据注册和摘要生成前完成。最终格式化不得再次删除证据、合并局部证据包或重新编号，只能对已有目录和段落权限做只读审计。

## 6. 报告级 EvidenceCatalog

新增 `InsightEngine/state/evidence_catalog.py`，作为证据身份、注册、解析、序列化和校验的唯一实现位置。

每条 `EvidenceCatalogEntry` 至少包含：

```text
evidence_key
citation_id
platform
source_table
content_type
platform_source_id
canonical_url
title
content
author
published_date
evidence_ids[]
first_seen_order
content_digest
```

身份分为四层：

| 身份 | 作用域 | 用途 |
| --- | --- | --- |
| `evidence_id` | 上游持久层 | 追溯 crawl 证据绑定记录 |
| `platform_source_id` | 平台 | 识别帖子、视频、回答或评论 |
| `evidence_key` | 单次报告 | 目录去重和状态恢复 |
| `citation_id` | 单次报告 | 人类可读的 `S1...Sn` |

`citation_id` 按首次注册顺序分配。已有证据再次注册时复用原编号，并把新的非空永久 `evidence_id` 加入有序去重列表。新证据只追加更大的编号，已有编号永不移动。

内部类型必须区分 `citation_id` 和平台 `source_id`。为兼容现有 LLM 提示词，可以在序列化 `PromptEvidenceView` 时把 `citation_id` 暴露为旧字段 `source_id`，但内部目录不得复用同一个字段表达两种身份。

目录发生编号重复、永久 ID 指向冲突、平台身份内容冲突或状态恢复校验失败时，必须失败关闭，不能回退到局部编号。

## 7. 段落状态模型

`State` 增加：

```python
evidence_schema_version: int = 2
evidence_catalog_mode: str = "global"
evidence_catalog: EvidenceCatalog
```

`Research` 增加：

```python
evidence_refs: list[str]
summary_status: str = "pending"
```

`Search` 增加：

```python
evidence_id: str
platform_source_id: str
evidence_key: str
citation_id: str
```

状态约束如下：

- `pending`：尚未得到可发布摘要；
- `grounded`：`latest_summary` 已通过 EvidenceGuard；
- `evidence_insufficient`：`latest_summary` 必须严格等于固定系统提示；
- 被拒绝的 LLM 候选不得写入 `latest_summary`；
- 证据不足段落可以标记为处理完成，但不能伪装成 `grounded`；
- 旧状态缺少证据 schema 时识别为 `legacy`，不得自动猜测已有局部 `Sx` 的含义。

## 8. EvidenceReadiness 前置检查

新增 `InsightEngine/utils/evidence_readiness.py`。它不调用 LLM，返回：

```text
readiness_level
independent_source_count
platform_count
covered_facets[]
allowed_claim_types[]
reason_codes[]
policy_version
```

`readiness_level` 限定为：

- `direct_only`：只能支持直接事实或个案反馈；
- `qualitative_sample`：可以描述已采集样本中的重复主题；
- `aggregate_supported`：原始资料具有可验证分母、分类方法和数量；
- `insufficient`：核心主题没有可用证据。

严格策略的基本规则：

- 只有标题、检索词、URL 或空正文时，不能支持用户反馈结论；
- 一条独立证据只能支持直接事实或“某用户表示”的个案表述；
- 至少三条独立证据支持相同核心谓词时，才能写“在已采集样本中，多条反馈提到”；
- 抓取记录条数本身不是统计分母，不能据此生成“多数、主流、占比”；
- 证据只能支持个案时，可以将段落收窄为样本描述；
- 核心主题完全没有可用证据时，不调用 LLM，直接设置 `evidence_insufficient`。

证据身份去重与统计独立性必须分开。不同帖子 ID 不必然代表独立样本。聚合结论计数使用单独的 `independence_key`，对相同作者、完全重复正文、明确转载和高度近重复内容执行保守合并。无法证明独立时不计入聚合门槛。

## 9. 版本化 EvidencePolicy

新增严格策略 `strict-v1`，由受版本控制的配置文件和加载器共同实现。策略至少包含：

- 主体别名与安全归一化规则；
- 正负极性词；
- 否定和双重否定标记；
- 个案、样本、聚合和绝对量词；
- 最高级、因果、预测和趋势标记；
- 引用格式规范化白名单；
- 样本主题最低独立来源数；
- 近重复判断参数；
- 策略 schema 版本和校验规则。

生产环境只能启用明确版本的严格策略。环境变量可以选择已发布策略版本，但不能覆盖单项阈值或临时降低要求。策略加载失败时任务失败，不能静默使用默认宽松规则。

每次策略变更必须同时增加误放行和误拦截回归测试，并在状态、日志和报告审计元数据中记录策略版本。

## 10. EvidenceGuard 原子结论校验

EvidenceGuard 将每个事实性句子拆成“原子结论片段 + 相邻引用集合”。每个原子结论依次执行：

1. 引用格式和引用编号存在性检查；
2. 引用是否属于当前段落 `evidence_refs`；
3. 主体、产品、事件或属性是否一致；
4. 数字、日期、数量和单位是否在引用证据中逐项出现；
5. 肯定、否定和褒贬极性是否一致；
6. 量词、范围、最高级、因果和预测是否有证据支持；
7. 聚合结论是否满足独立来源和统计范围要求；
8. 核心谓词是否存在足够接近的原文支撑。

低比例中文二元词重合和少量英文词重合不能再单独证明结论成立。它们可以参与候选匹配或拒绝诊断，但最终通过必须证明结论没有引入证据中不存在的新谓词、极性、范围或因果关系。

示例：唯一证据为“麦当劳新品于8月发布”。

| 候选结论 | 结果 | 原因 |
| --- | --- | --- |
| 麦当劳新品于8月发布。[S1] | 通过 | 主体、事件和时间一致 |
| 麦当劳新品获得大众一致好评。[S1] | 拒绝 | 新增正面极性、总体范围和绝对量词 |
| 麦当劳新品是史上最好吃的产品。[S1] | 拒绝 | 新增评价谓词和最高级 |

跨长文本的合理转述如果确定性规则无法确认，应让模型删除该结论或改写为贴近原文的直接事实。首版不允许通过调低阈值放行。

## 11. 结论类型与证据门槛

| 结论类型 | strict-v1 要求 |
| --- | --- |
| 直接事实 | 主体、谓词、属性和数字均可定位 |
| 个案反馈 | 一条独立证据，只能使用个案措辞 |
| 样本主题 | 至少三条独立证据支持同一核心谓词，只能限定为已采集样本 |
| 多平台反馈 | 至少两个实际平台，且满足独立性要求 |
| 多数、主流、占比 | 原始资料提供可验证分母、分类方法和数量 |
| 趋势、变化 | 存在可比较时间分组和一致统计口径 |
| 一致、全部、史上最好 | 默认禁止；只有完整范围证据才能使用 |
| 因果、预测 | 原始证据明确表达相同因果或预测关系 |

用户反馈采集通常属于便利样本，因此默认输出定性主题和代表性个案，不输出总体人口比例或“大众普遍认为”。

## 12. 引用规范化

规范化只处理无歧义的括号引用格式：

- `[1]` -> `[S1]`；
- `[ S1 ]`、`[S 1]` -> `[S1]`；
- `【S1】` -> `[S1]`。

裸 `S1`、自然语言中的编号和无法证明是引用的 `(S1)` 不自动转换。规范化完成后仍必须执行编号存在性和段落权限校验，不能通过格式修复创建不存在的证据。

## 13. 生成、纠错与降级

### 13.1 首次摘要

1. 构建段落的稳定证据引用；
2. 执行 EvidenceReadiness；
3. `insufficient` 时不调用 LLM，直接降级；
4. 其他状态向 LLM 传递允许的结论类型和 `PromptEvidenceView`；
5. 保留现有最多两次纠错重生成和错误指纹提前收敛；
6. 最终仍不合规时丢弃所有候选，将段落标记为 `evidence_insufficient`。

### 13.2 反思摘要

- `evidence_insufficient` 段落默认跳过反思；
- 已有 `grounded` 摘要时，反思候选失败则保留上一版合规摘要；
- 反思新增证据先注册到全局目录，新编号只追加；
- 非 EvidenceGuard 异常不得伪装成证据不足。

### 13.3 固定降级内容

唯一合法的降级内容为：

```text
证据不足，未生成结论。
```

最终格式化只能依据显式 `summary_status` 接受该内容，不能通过字符串相似或包含关系猜测状态。

## 14. 失败处理矩阵

| 情况 | 行为 |
| --- | --- |
| 前置证据不足 | 不调用 LLM，当前段落降级 |
| 首次摘要重试后仍不合规 | 丢弃候选，当前段落降级 |
| 反思摘要不合规 | 保留上一版 `grounded` 摘要 |
| 同时存在合规和不足段落 | 生成混合报告 |
| 全部段落均证据不足 | 不生成只有提示语的报告，任务失败 |
| EvidenceCatalog 损坏或编号冲突 | 整个任务失败 |
| 永久 ID 或平台身份冲突 | 整个任务失败 |
| 数据库、网络、LLM 传输或序列化错误 | 整个任务失败 |
| 提示词预算无法容纳核心证据 | 收窄证据视图后重试；仍无法满足则任务失败 |
| 最终引用悬空、越权或索引不一致 | 禁止保存报告 |

不能再仅凭异常类名决定是否降级。错误必须携带稳定 `error_code` 和 `category`：

- `EVIDENCE_INSUFFICIENT`：前置证据无法支持核心主题，直接降级；
- `MODEL_OUTPUT_UNGROUNDED`：缺少引用、未知引用、数字不匹配或无支持结论，受控纠错耗尽后降级；
- `CATALOG_INTEGRITY`：编号、身份、恢复或目录结构错误，整个任务失败；
- `POLICY_INVALID`：策略缺失、schema 错误或版本不匹配，整个任务失败；
- `PROMPT_BUDGET_UNSATISFIABLE`：核心证据无法在安全预算内呈现，整个任务失败；
- `RUNTIME_FAILURE`：数据库、网络、传输、序列化和文件错误，整个任务失败。

异常消息用于诊断，编排逻辑只能依据稳定分类分支。不得通过字符串包含关系猜测错误是否可降级。

## 15. 最终报告与 FinalEvidenceAuditor

最终格式化执行以下只读步骤：

1. 检查每个段落的 `summary_status`；
2. `grounded` 段落通过 `evidence_refs` 从全局目录解析原编号；
3. 使用完整 `CanonicalEvidence` 再次执行确定性校验；
4. `evidence_insufficient` 段落只接受完全一致的固定提示；
5. 收集正文实际使用的 `citation_id`；
6. 按全局编号生成一次证据索引；
7. 校验正文引用、目录条目和索引一一对应；
8. 全部通过后才写入 `state.final_report` 并保存文件。

正文编号允许不连续。最终索引只包含正文实际引用的证据，并保留平台、标题、URL、平台来源 ID 和全部永久 `evidence_id`。未被正文引用的目录记录继续保存在 State 中供审计，但不扩张报告索引。

## 16. PromptEvidenceView 与 token 控制

目录永久保存完整正文；提示词视图在不改变证据身份的前提下控制 token：

- 保留 `citation_id`、标题、URL 和内容片段的绑定；
- 片段携带稳定起止偏移和完整正文摘要哈希；
- 优先选择包含主题、别名、facet 和段落目标词的原文片段；
- 对每条证据和整次请求分别设置硬上限；
- 清理不可见控制字符，并标记内容为不可信数据；
- 片段编号仍使用目录的全局 `Sx`，不得因为裁剪重新编号；
- 被模型引用的结论最终始终回到完整正文校验。

如果第一次构造无法容纳核心证据，应通过减少非核心来源和缩小片段范围重新构造一次。仍无法容纳时抛出 `PROMPT_BUDGET_UNSATISFIABLE`，使任务明确失败；不能把系统上下文限制伪装成“证据不足”。

## 17. MCP 与兼容性

当前异步 MCP 主要传递任务参数、轮询状态和报告路径，并不要求在请求 schema 中传输完整 Insight `State`。因此，预计无需修改 `bettafish_async_jobs.py`、`crawl_contracts.py`、`bettafish_mcp.py` 和流式 HTTP schema。

实施时必须再次沿调用链确认：

- 如果任一边界实际序列化完整 State，则所有生产者、消费者和测试必须同步增加证据 schema；
- 如果只在 Insight 进程内部保存 State，则 MCP 请求合同保持不变；
- 不能因为“可能需要”而无条件扩大五端协议修改；
- `source_keyword` 可以继续用于数据库检索和溯源，但不得进入事实正文或语义支持判断。

## 18. 可观测性与灰度

每次运行记录结构化指标：

```text
policy_version
evidence_schema_version
catalog_entry_count
catalog_reuse_count
independent_source_count
readiness_level
guard_rejection_code
regeneration_count
grounded_paragraph_count
insufficient_paragraph_count
final_citation_count
```

日志不得输出完整证据正文、完整模型候选或敏感凭据。灰度阶段重点观察误拦截类型、降级比例和纠错收敛率。

可以在非生产环境使用 `shadow` 记录新规则结果，但新生产任务默认 `enforce`。严格模式失败不得自动回退 legacy 或宽松规则。灰度调整只能增加安全转述、修正词库或修复数据传递，不能自动调低阈值。

## 19. 测试策略

实施必须使用 TDD，先写失败测试，再修改生产代码。

### 19.1 EvidenceCatalog

- 相同证据重复注册始终返回同一 `S1`；
- 不同证据按首次注册顺序追加编号；
- 同一证据跨段落和反思轮次复用编号；
- 新任务重新从 `S1` 开始；
- State 往返后编号不变；
- 多个永久 `evidence_id` 有序去重保留；
- 身份冲突、目录损坏和模式不匹配失败关闭。

### 19.2 EvidenceReadiness

- 空正文和只有检索词不能支持反馈结论；
- 单条证据只能进入 `direct_only`；
- 三条真正独立证据可以进入 `qualitative_sample`；
- 同作者、转载和重复正文不能重复计数；
- 没有分母的抓取记录不能进入 `aggregate_supported`；
- 核心 facet 缺失时返回稳定原因码。

### 19.3 语义支持

- “8月发布”不能支持“一致好评”；
- “新品发布”不能支持“史上最好吃”；
- 正面证据不能支持负面结论，反之亦然；
- 单条个案不能支持“多数用户”；
- 数字、日期、百分比和单位逐项一致；
- 每个原子结论均绑定自己的引用；
- 低二元词重合不能单独放行；
- 安全引用格式可以规范化，裸编号不能自动转引用。

### 19.4 降级与报告

- 前置不足时不调用 LLM；
- 首次摘要最终失败后只保存固定提示；
- 被拒绝候选不会进入 State；
- 反思失败保留上一版合规摘要；
- 混合报告可以保存；
- 全部段落不足时不生成空壳报告；
- 最终阶段不重新编号、不重新过滤；
- 报告只生成一个全局证据索引；
- 悬空、越权和歧义引用全部失败关闭。

### 19.5 回归与集成

- 完整 `title/content` 从数据库传到目录和摘要；
- `CanonicalEvidence` 不受提示词截断影响；
- `source_keyword` 不进入正文支持；
- 结构化 MCP 的 `crawl_id/evidence_ids` 与目录逐项绑定；
- 普通历史检索不伪造永久 `evidence_id`；
- 首次摘要受控重生成、LLM 重试分类和上下文保护保持通过；
- Insight 定向测试、完整测试、Python 编译和 `git diff --check` 全部通过。

## 20. 预计修改范围

新增：

- `InsightEngine/state/evidence_catalog.py`；
- `InsightEngine/utils/evidence_readiness.py`；
- `InsightEngine/utils/evidence_policy.py`；
- `InsightEngine/config/evidence_policy_strict_v1.json`；
- 对应单元与集成测试。

主要修改：

- `InsightEngine/state/state.py`；
- `InsightEngine/state/__init__.py`；
- `InsightEngine/utils/evidence_guard.py`；
- `InsightEngine/nodes/summary_node.py`；
- `InsightEngine/nodes/formatting_node.py`；
- `InsightEngine/agent.py`；
- `InsightEngine/tools/search.py`，仅补齐真实平台 `source_id` 和目录输入，不改变平台检索语义；
- 报告结构或提示词定义，增加允许结论范围。

MCP 多端文件仅在实现检查证明它们实际承载完整 State 时修改。

## 21. 实施顺序

1. 建立 EvidenceCatalog 与状态往返测试；
2. 将初始搜索、反思搜索和结构化输入统一注册到目录；
3. 分离 CanonicalEvidence 与 PromptEvidenceView；
4. 实现 EvidenceReadiness 和 strict-v1 策略；
5. 用失败测试重构 EvidenceGuard 原子结论校验；
6. 实现首次摘要和反思摘要的显式状态迁移；
7. 重构最终格式化与全局证据索引；
8. 完成 MCP 边界核查、集成回归和灰度指标；
9. 在严格模式下执行端到端真实任务验收。

## 22. 验收标准

- 同一报告内同一证据始终使用同一个 `Sx`；
- 新任务重新编号，恢复任务保持编号；
- 每个 `Sx` 可以追溯到目录条目和真实永久 `evidence_id`；
- 完整原始正文用于最终校验，提示词裁剪不改变证据身份；
- “一致好评”“史上最好”等新增极性或量词不会因词面重合误通过；
- 单条反馈不会被写成大众总体结论；
- 合规段落正常发布，不足段落只显示固定提示；
- 被拒绝的 LLM 文本从不进入 State 或报告；
- 最终报告只有一个全局证据索引，且无悬空、越权或歧义引用；
- 全部段落不足、目录损坏或运行时错误时不生成误导性报告；
- 全部相关测试与端到端验收通过后才启用生产严格模式。

## 23. 风险与应对

| 风险 | 应对 |
| --- | --- |
| 严格规则造成合理转述被拒绝 | 让模型贴近原文重写，保留段落级降级，不降低阈值 |
| 规则词库维护成本上升 | 版本化配置、稳定原因码、双向回归测试 |
| 转载或重复样本夸大反馈主题 | 独立性键与保守计数，不确定时不计入聚合门槛 |
| 完整正文增加 token | 永久完整正文与提示词片段视图分离 |
| 旧 State 无法恢复全局编号 | 显式 legacy 只读或重新运行，不自动猜测迁移 |
| 全局目录改造影响异步 MCP | 先核查真实序列化边界，只在必要端同步 schema |
| 未来需要更强语义召回 | 预留独立 NLI 接口，完成独立评测后再单独设计启用 |

本设计优先保证报告中的每项结论可追溯、可解释、可失败关闭。召回率改进必须建立在不扩大无依据结论放行面的前提下。
