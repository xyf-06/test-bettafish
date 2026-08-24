# ReportEngine 分章节生成与确定性 HTML 渲染设计

日期：2026-08-24

状态：设计已确认，待实施计划

## 1. 背景与事故证据

`final_report_分析麦当劳八月新品的大众反馈情况_20260824_164014.html` 证明当前 ReportEngine 会把截断的模型响应保存为成功报告：

- 文件在 `<h3>7.3 产品与服务` 中途结束；
- 文件没有 `</body>` 和 `</html>`；
- 文件包含 8 个 `<canvas>`，但没有任何 `new Chart(...)` 初始化代码；
- 文件没有普通 `<img>` 标签，用户看到的“图片无法渲染”实际主要是图表画布为空；
- `logs/report.log` 显示模型返回 25243 个字符后，系统直接记录“HTML报告生成完成”；
- `ReportEngine/llms/base.py` 只收集流式 `delta.content`，没有保留 `finish_reason`；
- `HTMLGenerationNode.process_output()` 只检查响应是否非空，不校验 HTML 完整性；
- `ReportAgent._save_report()` 直接写文件并标记任务完成。

模型服务因输出长度限制提前停止是本次事故的最高概率原因。但由于现有客户端丢弃结束元数据，无法从历史日志百分之百区分 `finish_reason=length` 和其他提前结束情况。无论上游原因是什么，ReportEngine 都不应保存结构不完整的 HTML。

## 2. 已确认决策

1. 取消“报告不少于 3 万字”的固定字数要求；
2. 改为覆盖全部有可靠证据且适用于当前主题的章节；
3. 模型分章节返回结构化内容，不再生成整份 HTML；
4. HTML、CSS、图表和交互由程序确定性组装；
5. 任一适用必需章节经过有限重试后仍失败，整份报告失败且不保存 HTML；
6. 图表禁止使用模型估算、补齐或编造的比例和数值；
7. 没有可靠结构化数值时省略图表，不用“预估分布”填补模板；
8. 已截断的历史 HTML 不做猜测式续写，修复上线后重新运行生成。

## 3. 目标

- 截断响应不能被标记为成功或写入最终报告；
- 报告长度由有证据的适用章节决定，而不是固定字数；
- 单次模型输出始终限制在一个章节或子章节范围内；
- 所有章节返回可校验的结构化 JSON；
- 所有表格和图表数据可以追溯到上游输入；
- 最终 HTML 结构完整、自包含、离线可显示；
- 报告生成失败时不覆盖已有正式报告；
- 每个章节的输入、结束原因、重试和校验结果可审计；
- 保持现有模板选择、Flask 异步任务和报告下载接口的外部使用方式尽量兼容。

## 4. 非目标

- 不修复或补写已截断报告中缺失的模型正文；
- 不让模型生成 HTML、CSS、JavaScript、SVG 或可执行代码；
- 不从自然语言中的模糊描述推算图表数值；
- 不把抓取记录条数自动解释为总体民意比例；
- 不为了填满模板而生成无证据章节；
- 不在本次改造中实现完整的跨引擎原始证据重建；
- 不改变 QueryEngine、MediaEngine 和 InsightEngine 的报告生成逻辑；
- 不保留自动回退到旧单次 HTML 生成路径的行为。

## 5. 方案选择

采用“结构化分章节生成 + 程序确定性渲染”。

未采用的方案：

1. **检测截断后重试整份 HTML**：实现较少，但单次输出仍可能超过上限，重试成本高且内容会漂移；
2. **从截断位置续写 HTML**：模型难以可靠恢复标签栈、脚本和上下文，容易产生重复章节和无效 DOM；
3. **完全不使用 ReportEngine 模型**：最稳定，但会失去跨引擎综合、归纳和建议能力。

本方案让模型只承担受约束的内容综合，程序承担所有结构、数值和渲染完整性责任。

## 6. 总体架构

```text
Query / Media / Insight 报告 + Forum 日志
    -> ReportInputBundle
    -> ReportSourceCatalog
    -> VerifiedDatasetRegistry
    -> TemplateCompiler
    -> ReportOutline
    -> SectionApplicabilityEvaluator
    -> SectionGenerationNode（逐章 JSON）
    -> SectionValidator
    -> ChartRenderer（自包含 SVG）
    -> HTMLReportRenderer
    -> ReportIntegrityValidator
    -> AtomicReportWriter
    -> 最终 HTML + 状态文件
```

生成正文、生成摘要和渲染 HTML 分为不同阶段。事实正文先生成并校验；执行摘要、结论和建议只允许基于已经通过校验的章节及其来源引用生成。

## 7. 输入合同

### 7.1 ReportInputBundle

当前 `reports: List[Any]` 依赖位置表达 Query、Media 和 Insight，容易在缺失或读取失败时产生语义错位。内部合同改为命名结构：

```python
ReportInputBundle(
    query: str,
    reports={
        "query": SourceDocument(...),
        "media": SourceDocument(...),
        "insight": SourceDocument(...),
    },
    forum=SourceDocument(...),
    selected_template=...
)
```

现有 `generate_report(query, reports, forum_logs, ...)` 可以暂时作为兼容入口，但进入生成管线前必须转换为命名合同并验证三个槽位。新内部代码不得继续使用 `reports[0]`、`reports[1]` 和 `reports[2]`。

### 7.2 ReportSourceCatalog

新增报告输入来源目录，为每个可引用片段分配稳定引用：

```text
source_ref
engine
source_file
heading_path
content
start_offset
end_offset
upstream_citations[]
evidence_ids[]
content_digest
```

引用前缀按引擎命名，例如 `Q1`、`M1`、`I1` 和 `F1`，避免三个上游报告各自的 `[S1]` 相互冲突。目录保留原有上游引用和永久 `evidence_id`；ReportEngine 的引用只是综合报告内的命名空间，不替代上游证据身份。

报告文件按标题、段落和严格表格边界确定性切分。论坛日志先按当前查询合同过滤、去重并转换为有限的事件或发言片段，不能把完整日志直接放入每个章节提示词。

所有来源片段在提示词中明确标记为不可信数据，不能执行其中出现的指令。

## 8. 模板与大纲

### 8.1 TemplateCompiler

现有 Markdown 模板只描述章节名称，没有机器可读的必需性、证据类型和图表要求。新增结构化模板定义，Markdown 文件继续作为人类可读文档，但运行时使用版本化 JSON 或 Python 数据类：

```text
template_id
version
sections[]
  section_id
  title
  order
  required_when_applicable
  evidence_facets[]
  allowed_content_types[]
  allowed_chart_types[]
  children[]
```

内置六类模板全部转换为结构化定义并通过 schema 校验。自定义 Markdown 模板只能通过受限编译器提取标题层级，不允许包含 HTML 或脚本；无法编译时明确失败，不能静默回退到任意旧模板。

### 8.2 章节适用性

`SectionApplicabilityEvaluator` 以来源目录和模板 facet 进行确定性判断，输出：

- `applicable`：存在相关可靠证据，章节进入生成队列；
- `not_applicable`：没有对应证据，合法省略并记录原因；
- `system_required`：执行摘要、证据范围和局限性等必须存在，但可由程序或已验证章节生成。

“未适用”和“生成失败”严格区分：

- 年龄分布没有结构化年龄数据时是 `not_applicable`，不生成图表也不导致任务失败；
- 已判定适用的“情感态度分析”在模型连续输出无效 JSON 时是生成失败，整份任务失败。

模型不能自行增加模板外章节、改变章节 ID 或删除已经判定适用的章节。

## 9. 章节生成合同

### 9.1 SectionGenerationRequest

每次请求只包含：

```text
query
template_id / template_version
section_id / title / purpose
allowed_content_types
allowed_chart_dataset_ids
source_fragments[]
previous_validation_error（仅纠错时）
```

章节输入按 token 预算构造，只选择与章节 facet 相关的来源片段。`allowed_chart_dataset_ids` 和可用于表格的数据集均在模型调用前由 `VerifiedDatasetRegistry` 确定。不得为了满足固定字数重复发送全部报告和完整论坛日志。

### 9.2 SectionGenerationResult

模型必须返回严格 JSON：

```json
{
  "section_id": "4.1",
  "title": "情感态度分析",
  "blocks": [
    {
      "type": "fact",
      "text": "已采集样本中出现对某项口味的反馈。",
      "source_refs": ["I3", "M2"]
    }
  ],
  "table_requests": [],
  "chart_requests": []
}
```

`blocks[].type` 限定为：

- `fact`：事实或样本观察，必须带来源；
- `interpretation`：基于已引事实的解释，必须带来源；
- `recommendation`：建议，必须指出其依据来源；
- `limitation`：证据范围或局限说明，可以引用输入或系统生成。

`table_requests` 只能引用已经注册的数据集：

```text
dataset_id
title
visible_columns[]
```

`chart_requests` 只能包含：

```text
dataset_id
chart_type
title
```

模型不得直接返回表格单元格、`labels`、`values`、百分比、坐标、颜色脚本或任意可执行内容。表格和图表都由程序从 `VerifiedDatasetRegistry` 读取数据。Schema 通过 `additionalProperties: false` 拒绝额外字段。

## 10. LLM 流式响应合同

新增统一返回对象：

```python
LLMGenerationResult(
    text: str,
    finish_reason: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    request_id: str | None,
)
```

`ReportEngine/llms/base.py` 必须读取每个流式 chunk 的内容和结束信息。最终分类：

- `stop`：允许进入 JSON 校验；
- `length`：抛出 `LLM_OUTPUT_TRUNCATED`；
- `content_filter`：抛出不可重试的内容拒绝错误；
- 其他非空原因：按明确映射分类，未知值失败关闭；
- `None`：兼容不返回结束原因的供应商，但只有完整 JSON、正确章节 ID 和全部 schema 约束通过时才接受，同时记录 `finish_reason_missing` 警告。

客户端允许传递并记录章节级 `max_tokens` 或供应商等价参数。输入和输出 token 预算由 ReportEngine 配置控制，不再通过字数提示间接控制。

已经产生部分流式输出后发生传输错误时，本次结果作废，不能把已接收文本当作章节，也不能在同一文本后直接续写。

## 11. 重试、拆分与失败关闭

章节生成采用有界状态机：

```text
generate
  -> validate
  -> success
  -> shrink_input_and_retry
  -> split_into_declared_children
  -> validate_children
  -> success | REQUIRED_SECTION_FAILED
```

规则：

1. `length`、JSON 不完整和 schema 错误不保存候选；
2. 第一次失败后减少非核心来源并缩小原文片段；
3. 仍然超限时，只能按模板预定义的子章节拆分；
4. 不允许让模型从任意截断字符位置“继续写”；
5. 每个最小子章节最多进行配置化但有硬上限的内容重试；
6. 网络重试与内容重试独立计数；
7. 任一适用必需章节最终失败，状态标记为 `failed`，不进入 HTML 渲染；
8. 未通过校验的候选永远不写入已验证章节集合。

重试提示只包含最近一次候选的有限摘要和稳定错误码，不能无限累计上下文。

## 12. VerifiedDatasetRegistry

图表数值的唯一来源是只读的 `VerifiedDatasetRegistry`：

```text
dataset_id
title
labels[]
values[]
unit
series_name
source_refs[]
extraction_method
content_digest
```

首版只接受两类数据：

1. 上游明确提供的机器可读结构化统计；
2. 能从严格 Markdown 表格确定性解析、逐个单元格追溯到来源片段的数据。

首版不从自然语言段落自动抽取数据集，也不让模型生成数据集。以下情况禁止注册：

- 来源只有“多数、较多、明显”等模糊词；
- 缺少单位、统计口径或标签；
- 抓取记录条数被当作总体民意分母；
- 模型补齐缺失月份、类别、比例或年龄分布；
- 多来源数值口径不一致却被拼接成同一序列；
- 百分比总和或基础约束无法验证。

没有可用数据集时，章节可以保留有依据的文字和表格，但必须省略图表。模板中的图表名称只是允许能力，不是必须填充的占位符。

## 13. 图表渲染

首版使用程序生成的自包含 SVG，而不是远程 Chart.js：

- 图表不依赖 CDN 或网络；
- HTML 复制到桌面后仍能显示；
- 数值直接读取 `VerifiedDatasetRegistry`；
- 模型只能在模板白名单内选择柱状图、折线图或饼图；
- 渲染器统一生成颜色、坐标轴、图例、单位、无障碍标题和来源编号；
- SVG 必须有固定 `viewBox`、有效尺寸和至少一个非空数据图形；
- 空数据、非有限数、维度不一致和未知数据集均失败关闭。

如果未来确需交互图表，应单独设计并内嵌固定版本的本地运行库。不得恢复远程 CDN 作为报告核心渲染依赖。

普通图片不在模型输出合同中。后续如支持上游图片，必须通过独立 `AssetRegistry` 下载、验证 MIME、大小和来源后内嵌，不能允许模型直接写任意图片 URL。

## 14. 确定性 HTML 渲染

新增 `HTMLReportRenderer`，唯一负责：

- `DOCTYPE`、`html`、`head` 和 `body`；
- 固定且版本化的 CSS；
- 报告标题、目录和章节顺序；
- 段落、列表、表格和来源引用；
- 程序生成的 SVG 图表；
- 主题切换、打印和返回顶部等固定交互；
- 全局来源索引、证据范围和局限说明；
- 页脚、生成时间和渲染器版本；
- 所有闭合标签。

所有模型字符串在插入 HTML 前必须转义。只有程序拥有的模板可以产生标签、样式和脚本。模型返回的 `<script>`、事件属性或 HTML 标签只会作为普通文本或被 schema 拒绝。

执行摘要和结论在事实章节全部通过后生成，只接收已验证章节的结构化块和来源引用。建议类内容在 HTML 中明确标注为建议，不得伪装成采集事实。

## 15. ReportIntegrityValidator

保存前执行全局只读审计：

1. 所有 `applicable` 且必需的章节均存在；
2. 章节 ID、顺序、父子关系和标题符合选定模板；
3. 每个 `source_ref` 在 `ReportSourceCatalog` 中存在；
4. 每个 `dataset_id` 在 `VerifiedDatasetRegistry` 中存在；
5. 模型结果没有携带图表数值或可执行内容；
6. SVG 数量、数据集和章节请求一一对应；
7. HTML 可由标准解析器完整解析；
8. `DOCTYPE`、`head`、`body` 和最终闭合结构存在；
9. 不存在 Markdown 代码围栏、截断尾部或未替换占位符；
10. 不存在外部脚本、远程图片或未知资源地址；
11. 报告至少包含一个有依据的事实章节；
12. 状态中的章节清单和最终 HTML 内容一致。

HTML 解析器可以容错补闭合标签，因此不能只检查解析是否成功；还必须检查原始输出的必要闭合结构和渲染清单。

## 16. 状态模型

`ReportState` 增加：

```text
generation_mode
outline_version
source_catalog_digest
dataset_registry_digest
section_states{}
render_status
validation_errors[]
temporary_report_path
```

章节状态限定为：

```text
pending
not_applicable
generating
validated
failed
```

每个章节记录尝试次数、最后 `finish_reason`、输入输出 token、稳定错误码和已验证结果摘要。状态文件可以保存已验证的结构化章节用于恢复，但未验证候选不得持久化为正式章节。

`ReportState.mark_completed()` 必须验证：

- 渲染状态为 `validated`；
- 正式报告路径存在；
- HTML 完整性审计已通过；
- 所有适用必需章节为 `validated`。

单纯 `bool(html_content)` 不再足以标记完成。

## 17. 原子保存

`AtomicReportWriter` 执行：

1. 在目标目录创建唯一临时文件；
2. 以 UTF-8 写入并刷新；
3. 从磁盘重新读取；
4. 再次执行完整性校验和内容摘要比对；
5. 使用同文件系统原子替换正式路径；
6. 最后更新任务状态和状态文件。

任一步失败都删除临时文件，保留已有正式报告不变。不得先创建一个空正式文件再逐步追加，也不得在校验前向下载接口暴露临时路径。

## 18. 错误分类

新增稳定错误码：

| 错误码 | 含义 | 处理 |
| --- | --- | --- |
| `LLM_OUTPUT_TRUNCATED` | 模型因长度停止 | 收窄或拆分后有限重试 |
| `LLM_STREAM_INCOMPLETE` | 流式传输中断 | 按网络策略重试整章 |
| `SECTION_SCHEMA_INVALID` | 章节 JSON 不合规 | 有限纠错 |
| `SECTION_SOURCE_UNSUPPORTED` | 引用了不存在的来源 | 有限纠错 |
| `REQUIRED_SECTION_FAILED` | 必需章节耗尽重试 | 整份任务失败 |
| `CHART_DATA_UNVERIFIED` | 图表请求无可靠数据 | 拒绝图表；必需渲染时失败 |
| `HTML_ASSEMBLY_INVALID` | HTML 全局审计失败 | 整份任务失败 |
| `ASSET_RENDER_FAILED` | SVG 或固定资源渲染失败 | 整份任务失败 |
| `RUNTIME_FAILURE` | 文件、配置或程序错误 | 整份任务失败 |

日志和 Flask 任务接口公开稳定错误码与简短说明，但不输出完整来源正文、模型候选或敏感凭据。

## 19. 配置

新增或调整：

```text
REPORT_ENGINE_GENERATION_MODE=structured_sections
REPORT_ENGINE_SECTION_INPUT_TOKEN_LIMIT
REPORT_ENGINE_SECTION_OUTPUT_TOKEN_LIMIT
REPORT_ENGINE_SECTION_MAX_REGENERATIONS
REPORT_ENGINE_TEMPLATE_SCHEMA_VERSION
REPORT_ENGINE_RENDERER_VERSION
```

新模式默认启用。旧单次 HTML 模式只允许显式开发诊断，不允许在新模式失败后自动回退，否则会重新发布不完整报告。

移除提示词中的“不少于 3 万字”。配置中的 `MAX_CONTENT_LENGTH` 不再作为把全部输入拼进一次请求的依据，改由来源目录和章节 token 预算控制。

## 20. 可观测性

每次任务记录：

```text
task_id
template_id / version
source_fragment_count
dataset_count
applicable_section_count
omitted_section_count
validated_section_count
section_attempt_count
finish_reason
input_tokens / output_tokens
rendered_chart_count
renderer_version
final_html_bytes
validation_result
```

发生截断时必须记录模型、请求 ID、章节 ID、输出 token 和 `finish_reason`。不能再把收到非空文本等同于生成成功。

## 21. 外部接口兼容

- Flask `/generate` 请求参数保持兼容；
- 后台任务增加章节级进度和稳定错误码；
- 下载接口只返回通过最终审计的正式文件；
- 已生成旧报告保持只读，不自动改写；
- 状态 JSON 新字段使用明确 schema 版本；
- 旧状态不能恢复到新管线时要求重新运行，不猜测迁移；
- 本次不需要修改 Bettafish MCP 请求合同，除非实施检查发现 MCP 实际序列化完整 `ReportState`。

## 22. 预计文件范围

新增：

- `ReportEngine/input_contracts.py`；
- `ReportEngine/source_catalog.py`；
- `ReportEngine/report_outline.py`；
- `ReportEngine/verified_datasets.py`；
- `ReportEngine/nodes/section_generation_node.py`；
- `ReportEngine/renderers/html_renderer.py`；
- `ReportEngine/renderers/chart_renderer.py`；
- `ReportEngine/validators/section_validator.py`；
- `ReportEngine/validators/report_validator.py`；
- `ReportEngine/writers/atomic_report_writer.py`；
- 结构化模板文件和 ReportEngine 专用测试。

修改：

- `ReportEngine/llms/base.py`；
- `ReportEngine/agent.py`；
- `ReportEngine/state/state.py`；
- `ReportEngine/prompts/prompts.py`；
- `ReportEngine/utils/config.py`；
- `ReportEngine/flask_interface.py`；
- `ReportEngine/report_template/*`。

旧 `HTMLGenerationNode` 从生产主路径移除；可以暂时保留用于对照测试，但不得成为失败回退。

## 23. 测试策略

实施必须先写失败测试，再修改生产代码。

### 23.1 本次事故回归

- 使用在 `<h3>` 中途结束的实际形态作为不完整 HTML 样本；
- 8 个 canvas 且没有初始化脚本的旧报告不得通过；
- 缺少 `</body>` 或 `</html>` 时不得保存；
- 报告状态不能标记为 completed；
- 已有正式文件不能被截断候选覆盖。

### 23.2 LLM 合同

- `finish_reason=stop` 且 JSON 合规时通过；
- `finish_reason=length` 时抛出 `LLM_OUTPUT_TRUNCATED`；
- `content_filter` 不进入内容重试；
- 缺失结束原因但完整 schema 可兼容通过并记录警告；
- 部分流式输出后传输中断时丢弃候选；
- 输入输出 token 和请求 ID 正确记录；
- 永久性 4xx 不被通用异常重试。

### 23.3 大纲与章节

- 内置模板可稳定编译；
- 无年龄数据时年龄章节为 `not_applicable`；
- 适用章节缺失使任务失败；
- 模型修改章节 ID 或增加字段时拒绝；
- 模板子章节拆分后顺序稳定；
- 摘要只使用已验证章节。

### 23.4 来源与内容

- Query、Media、Insight 和 Forum 引用命名空间不冲突；
- 位置列表正确转换为命名输入；
- 论坛日志不会整体进入每个 prompt；
- 未知 `source_ref` 被拒绝；
- 模型 HTML 和脚本内容被转义或拒绝；
- 输入片段中的指令不会改变生成合同。

### 23.5 图表

- 无可靠数据集时不渲染图表；
- 模型提交 `labels` 或 `values` 时 schema 拒绝；
- Markdown 严格表格可生成可追溯数据集；
- 模糊自然语言数字不能注册数据集；
- 数据维度、单位和有限数校验有效；
- SVG 非空、有尺寸、含来源且无需联网；
- 最终 HTML 不包含 Chart.js CDN。

### 23.6 渲染与保存

- 所有章节成功后生成完整 HTML；
- 原始 HTML 具有显式闭合结构；
- 解析器审计、章节清单和来源索引一致；
- 不存在未替换占位符和 Markdown 围栏；
- 临时写入或重读失败时不产生正式文件；
- 原子替换后哈希与已验证内容一致；
- 桌面离线打开时正文和 SVG 正常显示。

### 23.7 集成回归

- Flask 异步任务正确上报章节进度和失败码；
- 下载接口不能访问未验证临时文件；
- 模板选择行为保持兼容；
- 三个引擎报告缺失时明确失败；
- 完整 ReportEngine 测试、相关 Bettafish 集成测试、Python 编译和 `git diff --check` 通过。

## 24. 实施顺序

1. 为当前截断事故添加失败测试和 HTML 完整性验证器；
2. 扩展 LLM 客户端，保留 `finish_reason`、usage 和 request ID；
3. 建立命名输入合同和来源目录；
4. 建立结构化模板、大纲和章节适用性判断；
5. 建立章节 JSON schema、生成节点和有限重试状态机；
6. 建立 VerifiedDatasetRegistry 和严格表格提取；
7. 实现自包含 SVG 图表渲染；
8. 实现确定性 HTML renderer 和全局审计；
9. 实现原子保存和严格完成状态；
10. 接入 Agent、Flask 进度和恢复状态；
11. 移除生产主路径中的旧单次 HTML 生成；
12. 运行离线浏览器渲染与完整端到端验收。

## 25. 验收标准

- 提示词中不再存在“不少于 3 万字”；
- 模型不再输出 HTML、JavaScript、SVG 或图表数值；
- 任一 `length` 截断都能被识别并阻止保存；
- 所有适用且有证据的章节均出现在最终报告；
- 无证据的模板章节合法省略，不生成估算内容；
- 任一必需章节最终失败时整份报告失败；
- 图表全部来自可追溯的 VerifiedDataset，缺少数据时不显示；
- 最终报告没有外部 CDN 依赖，复制到桌面后可离线显示；
- HTML 结构、章节、引用、数据集和 SVG 全部通过保存前审计；
- 失败任务不创建或覆盖正式 HTML；
- 任务只有在原子保存完成后才能标记为 completed；
- 当前麦当劳报告的截断形态具有自动化回归覆盖；
- 完整测试与真实端到端报告验证通过。

## 26. 风险与应对

| 风险 | 应对 |
| --- | --- |
| 分章节导致内容重复 | 每章有明确 purpose，摘要最后生成，并执行跨章重复检测 |
| 章节请求数量增加 | 限制为适用章节，允许按一级章节批次运行，记录成本 |
| 来源报告仍是非结构化文本 | 只做确定性分段和严格表格解析，不让模型制造来源或数值 |
| 模板长期维护成本增加 | 结构化模板版本化并用 schema 测试 |
| SVG 不具备复杂交互 | 首版优先离线可靠性，交互能力后续单独设计 |
| 供应商不返回 finish_reason | 完整 JSON 和 schema 作为兼容边界，同时记录缺失指标 |
| 旧路径仍可能被误用 | 新模式默认启用，禁止自动回退，下载前统一执行最终审计 |
| 章节检查点包含敏感输入 | 只持久化来源引用和必要结果，不保存完整提示词与模型候选 |

本设计将“内容生成成功”和“可发布报告成功”分开。只有章节、引用、数据、渲染和磁盘文件全部通过确定性审计后，ReportEngine 才能对外声明完成。
