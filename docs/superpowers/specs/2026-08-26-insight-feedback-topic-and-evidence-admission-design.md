# Insight 反馈主题解析与证据准入修复设计

日期：2026-08-26

状态：用户已确认方案，待实施计划

## 1. 背景与事故证据

用户查询：

```text
分析iPhone17的大众反馈情况
```

当前 `QueryContract` 错误生成：

```text
topic = iPhone17的大众
topic_aliases = []
facets = [反馈]
```

MindSpider 随后使用错误关键词 `iPhone17的大众` 和 `iPhone17的大众 反馈`。本次运行中，微博、知乎、B站和抖音成功，数据库统计得到 116 条内容和 2160 条评论；实时查询每次返回 80 条父内容和 80 条评论。数据库检索不是空的。

候选进入 Insight 后全部被拒绝：每个段落有 14 条 `SUBJECT_MISSING` 和 2 条 `SUBJECT_MISSING,FACET_MISSING`。最终 `search_history=0`，`_abort_realtime_report_without_evidence()` 抛出 `AllParagraphsInsufficientError`，页面将其包装为 `RUN_FAILED`。

事故由两个条件共同造成：

1. 反馈后缀按短规则优先剥离，`反馈情况$` 先于更完整的反馈意图匹配，留下错误主体 `iPhone17的大众`；
2. 前置主题过滤把 `source_keyword` 放入正文相关性文本，使只有采集关键词命中的记录通过；后续 EvidenceAdmission 正确地不把 `source_keyword` 当正文事实，因此又把这些记录全部判为 `SUBJECT_MISSING`。

## 2. 目标

- 将自然语言中的主体、受众和反馈意图稳定分离；
- 为产品型号生成严格、有限的正文别名；
- `source_keyword` 只证明本次采集归属，不能单独证明正文相关；
- 实时 SQL 同时要求本次采集归属和正文主体命中；
- 评论只能通过已验证父内容继承主体，不能通过关键词继承主体；
- 有实质内容且父内容已验证的评论可满足反馈 facet；
- 保持 EvidenceGuard 失败关闭：没有合格原始证据时仍禁止报告；
- 增加分层计数日志，能区分 SQL 无结果、正文过滤和证据准入拒绝。

## 3. 非目标

- 不增加 `__feedback=skip_reflect` 等嵌入 query 的控制后缀；
- 不让 LLM 决定研究主体；
- 不把 `source_keyword` 写入事实正文或作为准入证据；
- 不降低 EvidenceGuard、数字引用和 `search_history` 要求；
- 不修改 ReportEngine、MindSpider 登录流程或平台爬虫规则；
- 不把宽泛的 `iPhone`、`苹果手机` 默认视为 iPhone17 的同义词。

## 4. 模块一：QueryContract 自然语言意图解析

修改 `InsightEngine/utils/query_contract.py`。

### 4.1 解析顺序

在通用短后缀之前，先剥离完整、锚定在字符串末尾的反馈意图：

```text
(?:的)?
(?:大众|用户|消费者|公众|网民)?
(?:反馈|反映|评价|口碑|体验)
(?:情况)?
$
```

规则只作用于末尾完整意图，不在主题中间删除词语。最长、最具体规则优先，通用 `反馈情况$` 不得先截断完整短语。

预期：

```text
分析iPhone17大众反馈情况       -> topic=iPhone17, facet=反馈
分析iPhone17的大众反馈情况     -> topic=iPhone17, facet=反馈
分析iPhone17用户评价           -> topic=iPhone17, facet=评价
分析iPhone17的消费者口碑       -> topic=iPhone17, facet=口碑
分析大众汽车用户反馈           -> topic=大众汽车, facet=反馈
```

如果剥离后没有明确主体，例如“分析大众反馈情况”，必须抛出 `QUERY_CONTRACT_AMBIGUOUS`，不能猜测“大众”是品牌还是受众。

### 4.2 型号别名

对 `iPhone` 加数字型号使用确定性型号规则。iPhone17 的合同为：

```text
topic = iPhone17
topic_aliases = [
  iPhone 17,
  iPhone-17,
  苹果iPhone17,
  苹果 iPhone 17
]
```

默认不加入 `iPhone`、`苹果手机`、Pro、Pro Max 或其他代际，避免扩大研究范围。仅当用户明确指定“系列”时，才允许加入系列型号。

## 5. 模块二：实时 SQL 与前置主题过滤

修改：

- `InsightEngine/tools/search.py`
- `InsightEngine/utils/topic_filter.py`

### 5.1 SQL 约束

实时父内容查询必须同时满足：

```text
本次采集时间窗口
AND source_keyword 属于本次 crawl_keywords
AND 正文命中 topic 或 topic_aliases
```

禁止以下逻辑：

```text
正文命中 topic OR source_keyword 命中
```

`source_keyword` 只能出现在采集归属的 AND 条件中，不能出现在正文相关性的 OR 条件中。正文匹配必须覆盖标题和平台配置允许的正文列，并为 topic/每个 alias 使用独立参数。

### 5.2 前置过滤

将候选拆成：

```text
body_text = title + content + raw_content + URL 中可核验的主体信息
provenance_keyword = source_keyword
```

准入前置条件：

```text
provenance_keyword 属于本次采集关键词
AND body_text 命中 topic/topic_aliases
```

只有 `source_keyword` 命中而正文不命中时，必须记录 `KEYWORD_ONLY_HIT_DROPPED` 并拒绝。`source_keyword` 可用于采集归属审计，在正文已经相关后可用于确定性排序，但不能改变“不相关”为“相关”。

## 6. 模块三：评论通过已验证父内容继承主体

修改实时查询结果和证据转换链：

- `InsightEngine/tools/search.py`
- `InsightEngine/agent.py`
- 必要时扩展 QueryResult/证据字典的父级字段

实时查询必须先验证父内容正文命中主体，再查询和返回其评论。评论携带：

```text
parent_source_id
parent_source_table
parent_subject_verified = true
```

评论准入规则：

```text
评论 parent_id 绑定本次已验证父内容
AND 父内容已通过 topic/topic_aliases 正文校验
AND 评论正文具有实质内容
```

评论不能仅因 `source_keyword` 命中而继承主体。未找到父内容、父内容未通过主体验证或 parent_id 不一致时，评论必须拒绝。

## 7. 模块四：EvidenceAdmission 反馈语义

修改 `InsightEngine/utils/evidence_admission.py`。

父内容仍必须在标题/正文等原始字段中命中 topic/topic_aliases。`source_keyword` 不加入 `_evidence_text()`。

对于评论，以下条件可满足反馈 facet：

```text
content_type = comment
AND parent_subject_verified = true
AND parent_id/source_id 绑定有效
AND 评论正文具有实质内容
```

这样“信号差”“续航一般”“价格太贵”等真实评论无需重复写 iPhone17，也可以作为 iPhone17 的反馈证据。没有已验证父内容时，相同评论必须拒绝。

型号正文匹配使用规范化 alias：兼容空格、连字符和大小写，但必须保持型号边界，不能让 iPhone17 命中 iPhone170 或其他型号。

## 8. 数据流与失败处理

```text
原始用户 query
  -> QueryContract(topic, aliases, facets)
  -> MindSpider crawl_keywords
  -> 实时 SQL：窗口 AND 采集归属 AND 正文主体
  -> 父内容主题过滤
  -> 绑定父内容的评论
  -> EvidenceAdmission
  -> evidence catalog / search_history
  -> EvidenceGuard
```

没有合格记录时继续失败关闭，但应保留更具体的稳定诊断：

```text
raw_database_results
body_topic_matches
keyword_only_hit_dropped
parent_verified_comments
admission_rejected_subject
admission_rejected_facet
accepted_search_history
```

不得在日志中输出完整帖子正文、评论正文、提示词或敏感凭据。

## 9. 必须增加的测试

### 9.1 QueryContract

- `分析iPhone17大众反馈情况` -> topic `iPhone17`；
- `分析iPhone17的大众反馈情况` -> topic `iPhone17`；
- `分析iPhone17用户评价` -> topic `iPhone17`；
- `分析iPhone17的消费者口碑` -> topic `iPhone17`；
- `分析大众汽车用户反馈` -> topic `大众汽车`；
- `分析大众反馈情况` -> `QUERY_CONTRACT_AMBIGUOUS`；
- iPhone17 别名集合精确且不包含宽泛 iPhone/苹果手机/其他型号；
- 既有瑞幸、麦当劳、AI、多实体主题测试不回归。

### 9.2 实时 SQL

- `source_keyword` 只存在于采集归属 AND 条件；
- 正文相关 OR 仅包含 topic/topic_aliases 内容字段；
- 只有关键词命中、正文不命中的父记录不返回；
- iPhone17、iPhone 17、iPhone-17 正文均能命中；
- 其他型号和 iPhone170 不命中。

### 9.3 TopicFilter

- 正文无主体、只有 `source_keyword=iPhone17` -> 拒绝；
- 正文命中 alias、source_keyword 属于本次采集 -> 接受；
- 正文命中但 source_keyword 不属于本次 crawl -> 拒绝实时候选；
- source_keyword 继续保留在 provenance 输出中。

### 9.4 父帖与评论

- 已验证 iPhone17 父帖下“信号差”评论 -> 接受；
- 未验证父帖下相同评论 -> 拒绝；
- parent_id 不一致 -> 拒绝；
- 评论不得通过 source_keyword 单独继承主体；
- 小红书等单平台失败不影响其他成功平台的合格父帖/评论。

### 9.5 EvidenceAdmission 与集成

- 普通父内容必须正文命中主体；
- 已验证父帖的实质评论满足反馈 facet；
- 空评论、广告评论和无父级评论拒绝；
- 至少一条合格父内容或评论会进入 `search_history`；
- SQL 有结果但所有准入失败时仍触发 EvidenceGuard；
- 日志计数能准确区分关键词单独命中和正文准入失败。

## 10. 验收标准

- 两个已复现的 iPhone17 查询均产生 `topic=iPhone17`，不再产生 `iPhone17大众` 或 `iPhone17的大众`；
- `topic_aliases` 使用严格型号别名；
- 实时 SQL 不能由 `source_keyword` 单独放行正文；
- 前置过滤不能由 `source_keyword` 单独判定相关；
- 评论只有通过已验证父内容才能继承主体；
- 合格评论可以满足反馈 facet；
- 既有 EvidenceGuard 继续拒绝无原始证据的报告；
- 本次问题的单元测试、Insight 相关回归、compileall 和功能范围 `git diff --check` 通过。
