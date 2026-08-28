# QueryContract 主题识别与实时证据链改造报告

## 一、结论

本次 `没有 search_history 原始证据，禁止写入总结或报告` 的直接原因，不是 MindSpider 没有抓到数据，而是最终格式化阶段使用了与初次检索不一致的主题过滤条件，导致已有证据从 80 条被过滤为 0 条。

更深层的问题是：系统从长篇自然语言提示词中猜测主题，并在多个阶段重复解析。当前通过 `_KNOWN_ENTITY_RULES` 添加品牌规则只能临时止血，换主题后仍可能再次失败。

正确方向是让主题在入口处形成结构化、不可变的 `QueryContract`，随后由 MindSpider、数据库检索、`search_history`、最终格式化和证据守卫全链路复用。

## 二、已确认的故障链

1. 原任务主题被解析为截断的指令片段：

   ```text
   主题仅限小米汽车品牌整体，覆盖 SU7、SU7 Ultr
   ```

   不是干净的 `小米汽车`。

2. 知乎和 B 站数据已经写入数据库，按原任务时间、关键词和平台参数重放实时查询得到 80 条结果。

3. 初次搜索使用完整合同过滤，证据被保留，因此任务进入了 `90% / generating_final_report`。

4. 最终格式化只使用错误的 `topic_anchor` 字符串重新过滤，导致 80 条证据全部被删除。

5. 段落文本仍然存在，但最终证据包为空，`EvidenceGuard` 因此阻止报告写入。

相关代码：

- 主题解析：[InsightEngine/utils/query_contract.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/utils/query_contract.py:41)
- 最终报告组装：[InsightEngine/agent.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/agent.py:1207)
- 最终过滤：[InsightEngine/nodes/formatting_node.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/nodes/formatting_node.py:91)
- 证据守卫：[InsightEngine/utils/evidence_guard.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/utils/evidence_guard.py:187)

## 三、风险评估

### 1. 上游调用方仍只传长文本

如果 MCP、脚本或前端不传结构化 `query_contract`，旧入口仍会依赖自由文本解析。因此不能只修改 `query_contract.py`，还必须让上游入口能够传递结构化合同。

### 2. 删除 `compact[:30]` 可能暴露历史模糊问句

删除静默截断后，未明确写出主题的历史问句可能返回 `QUERY_CONTRACT_AMBIGUOUS`。这属于正确性改进，但必须先灰度观测，不能直接全量切换。

### 3. MCP 多端合同不一致

当前 `start_engine` 的运行链包含多个边界：

- `mcp_server/bettafish_mcp.py`
- `mcp_server/bettafish_mcp_streamable_http.py`
- `mcp_server/bettafish_async_jobs.py`
- `mcp_server/crawl_contracts.py`
- `InsightEngine/agent.py`

如果只在其中一处增加 `query_contract`，不同入口可能出现 schema 拒绝、handler 参数缺失、job JSON 丢字段或 worker 回退到旧文本解析。具体表现不一定都是“反序列化异常”，但都会造成合同丢失或解析路径不一致。

因此需要同步修改，但不应人工维护五份 schema。应由 `crawl_contracts.py` 提供唯一的合同 schema/校验函数，两套 MCP 前端复用它；异步 job 只保存 JSON-safe payload，worker 通过同一校验函数重建 `QueryContract`。增加 schema parity、job round-trip 和 worker reconstruction 测试，保证任一端漏字段都会在测试阶段暴露。

#### 推荐的最小安全方案

1. `crawl_contracts.py` 提供唯一的合同 schema、校验函数、`to_payload()` 和 `from_payload()`。
2. 两个 MCP 入口复用同一份 schema，并将 `query_contract` 传入 `start_engine_job()`。
3. `bettafish_async_jobs.py` 只保存 JSON-safe 字典，不直接序列化 Python dataclass。
4. worker 启动时通过统一函数重建 `QueryContract`，校验 `contract_id` 后再传给 engine。
5. `InsightEngine.agent.research()` 增加可选合同参数；合同存在时禁止再次调用 `QueryContract.from_query()`。
6. 增加三类测试：
   - stdio 与流式 HTTP 的 schema parity；
   - job JSON 序列化/反序列化 round-trip；
   - worker 重建合同后，`contract_id`、`topic`、`aliases`、`facets` 完全一致。

#### 错误类型处理

- MCP schema 未加字段：客户端被 `additionalProperties` 拒绝；
- handler 未传参数：调用时出现 `TypeError`；
- job payload 未保存字段：JSON 可能仍然合法，但 worker 会出现 `KeyError`、合同缺失或回退旧解析；
- worker 重建逻辑不一致：应返回明确的合同校验错误；
- Insight 未接收合同：不会立即报序列化错误，但会重新解析主题，重新触发此前的 `search_history` 证据丢失问题。

因此，应同步修改以下五个运行时边界：

1. `mcp_server/bettafish_async_jobs.py`
2. `mcp_server/crawl_contracts.py`
3. `mcp_server/bettafish_mcp.py`
4. `mcp_server/bettafish_mcp_streamable_http.py`
5. `InsightEngine/agent.py`

这里的“五个文件”是运行时边界数量，不是五份独立 schema。正确做法是“一份 schema、多个入口复用、异步边界 round-trip 校验”。

### 4. `_KNOWN_ENTITY_RULES` 不能继续扩张为主题白名单

规则可保留用于已确认主题的别名和 facets 补充，但不能负责决定所有主题。否则每增加一个品牌都需要修改代码。

### 5. 实时 SQL 可能混入历史同关键词数据

当前 [search.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/tools/search.py:496) 将时间窗口和 `source_keyword` 用 `OR` 连接。仅匹配关键词的历史记录也可能进入本轮证据，和“不得用历史库旧内容填补”冲突。

### 6. 抓取时间不等于发布时间

当前实时查询主要限制 `last_modify_ts`，不能单独保证帖子发布时间属于用户要求的日期范围。发布时间必须作为独立条件处理。

## 四、具体改造方案

### 阶段一：建立结构化合同边界

修改 [query_contract.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/utils/query_contract.py)：

- 增加 `to_filter_payload()`，只输出 `contract_id`、版本、原始请求、主题、别名和 facets 等 JSON-safe 字段。
- 支持通用句式：`主题仅限 XX`、引号主题和明确的短主题行。
- 删除成功的 `compact[:30]` 兜底。
- 增加 `QueryContractAmbiguousError`，错误码固定为 `QUERY_CONTRACT_AMBIGUOUS`。
- 解析不到唯一主题时停止，不生成猜测主题。

### 阶段二：贯通 MCP 和 Insight

修改：

- `InsightEngine/agent.py`
- `mcp_server/bettafish_async_jobs.py`
- `mcp_server/crawl_contracts.py`
- `mcp_server/bettafish_mcp.py`
- `mcp_server/bettafish_mcp_streamable_http.py`

具体要求：

- `research()` 支持可选的 `query_contract` 参数。
- 传入合同后，禁止下游再次调用 `QueryContract.from_query()`。
- `start_engine` 支持可选结构化合同，并复用 `start_crawl` 的校验规则。
- 没有合同的旧调用标记为 `contract_source=legacy_text`。
- 模糊旧调用在 worker 启动前被 MCP 捕获，并返回：

  ```text
  无法确定研究主题，请按“主题仅限 XX”提供主题，或传入 query_contract。
  ```

### 阶段三：统一证据过滤

修改 [agent.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/agent.py:1216) 和 [formatting_node.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/nodes/formatting_node.py:93)：

- 报告数据携带完整 `topic_contract`。
- 最终格式化使用同一合同过滤，不再只使用 `topic_anchor` 字符串。
- 旧格式没有 `topic_contract` 时，根据 `topic_anchor`、`topic_aliases`、`facets` 重建过滤合同。
- 如果过滤前有证据、过滤后变成 0 条，报出“最终主题过滤删除全部证据”的明确错误，不再伪装成“没有 search_history”。

### 阶段四：收紧实时证据边界

修改 [search.py](E:/BETTAFISH_SSH_4090_RTC/.worktrees/structured-crawl-mcp/InsightEngine/tools/search.py:477)：

- 时间窗口和本轮关键词必须使用 `AND`。
- `finished_at` 保留毫秒或微秒，避免截掉抓取结束前最后一秒的数据。
- 按各平台实际发布时间字段增加用户日期范围过滤。
- 并发任务场景下，长期方案应为记录绑定 `crawl_id/contract_id`，仅靠时间和关键词不能完全证明任务归属。

## 五、灰度策略

在删除旧兜底前，先旁路运行严格解析器，只记录结果，不改变旧任务行为。至少记录：

```text
explicit
quoted
generic_boundary
known_entity
legacy_fallback
ambiguous
```

推荐顺序：

1. 先上线合同载荷、错误码、实时 SQL 测试和监控字段。
2. 再让 MCP/Insight 支持显式 `query_contract`。
3. 修复最终格式化的合同不一致问题。
4. 影子观测历史问句的歧义率和旧实体回归结果。
5. 确认可接受后，再启用严格模糊拒绝并删除 `compact[:30]`。

## 六、验收标准

- 新主题无需修改 `_KNOWN_ENTITY_RULES` 即可通过结构化合同研究。
- 同一合同在抓取、查询、过滤和最终格式化阶段保持一致。
- 初次过滤保留的证据不会在最终格式化阶段被全部删除。
- 模糊问句不会静默生成错误主题。
- MCP 对模糊问句返回明确可操作的提示，而不是 worker 堆栈。
- 实时查询不会仅因关键词相同而接纳历史记录。
- 既有詹记、瑞幸、苹果手机和人工智能测试结果保持不变。
- 未注册的新主题、历史兼容调用和无证据报告均有回归测试覆盖。

## 七、当前状态

本报告和对应实施计划已生成；本轮未修改生产代码，也未生成新的研究结论或用户反馈报告。
