# Insight 完整证据内容兼容设计

日期：2026-08-24

## 背景

InsightEngine 从 MediaCrawler 数据库读取平台内容后，会先封装为
`QueryResult`，再写入段落的 `search_history`，最后交给 EvidenceGuard
校验总结是否得到原始证据支持。

当前非实时查询使用以下互斥回退方式生成 `title_or_content`：

```python
row.get("title") or row.get("content") or row.get("desc") or row.get("content_text")
```

当记录同时具有标题和正文时，标题之后的描述或正文会被丢弃。Insight
随后又把同一个 `title_or_content` 同时写入 `title`、`content` 和
`raw_content`，因此 EvidenceGuard 实际收到的证据可能只剩标题。该问题
会造成有依据的总结被误判为缺少原始文本支撑。

## 目标

1. 保留平台记录中已有的标题、描述和正文，不再用互斥 `or` 丢弃字段。
2. 保持 `QueryResult.title_or_content` 的现有调用兼容性。
3. 让初始搜索、反思搜索、主题过滤和情感分析使用一致的完整正文。
4. 保持 EvidenceGuard 失败关闭，不通过放宽校验掩盖上游证据损失。
5. 不修改 MediaCrawler 数据库表，不引入 DDL 或 MCP schema 变更。

## 非目标

- 本次不修改 EvidenceGuard 的多来源联合支持算法或词面匹配阈值。
- 本次不修改 QueryEngine、MediaEngine 或 ForumEngine。
- 本次不把 `source_keyword`、搜索词、报告计划或段落标题写入证据正文。
- 本次不新增第三份持久化正文 `raw_content`。

## 数据契约

### QueryResult

在 `InsightEngine/tools/search.py` 的 `QueryResult` 上增加两个带默认值的
兼容字段：

```python
title: str = ""
content: str = ""
```

字段语义如下：

| 字段 | 语义 | 主要调用方 |
|---|---|---|
| `title_or_content` | 兼容展示文本，取 `title or content` | 日志预览、旧调用、URL 缺失时去重 |
| `title` | 数据库原始标题；没有标题时为空 | search_history、EvidenceGuard |
| `content` | 原始正文相关字段去空、去重后的换行组合；正文不存在时回退到标题 | search_history、EvidenceGuard、情感分析 |
| `source_keyword` | 触发检索的溯源元数据 | 审计和查询溯源，不参与事实正文构造 |

新增字段均有默认值，因此现有只传 `title_or_content` 的构造调用和测试
继续有效。

### Search 状态

`InsightEngine.state.Search` 已经包含 `title` 和 `content`，其
`to_dict()`/`from_dict()` 也已序列化这两个字段。本次只把完整值写入现有
字段，不修改状态 JSON schema，也不新增 `raw_content`。

EvidenceGuard 当前优先读取 `content`，仅当 `content` 为空时才回退到
`raw_content`，所以完整正文写入 `content` 即可。

## 结构化提取

在 `MediaCrawlerDB` 中提供唯一的内部结构化文本提取入口，负责：

1. 将 `None` 转为空字符串并执行首尾空白清理。
2. 按平台声明的正文列顺序读取字段。
3. 对完全相同的非空字段去重，同时保留原始文本内容和顺序。
4. 使用换行连接多个正文片段，不生成证据中不存在的描述性标签。
5. 正文组合为空时用标题作为 `content` 的兼容回退。
6. 生成 `title_or_content = title or content`。

建议以小型私有帮助函数表达职责，而不是在每个查询方法中复制字段
拼装逻辑。帮助函数只接受受信任的平台字段配置，不接受用户输入作为
列名。

## 平台字段映射

| 数据表 | `title` | `content` 来源 |
|---|---|---|
| `bilibili_video` | `title` | `desc` |
| `douyin_aweme` | `title` | `desc` |
| `kuaishou_video` | `title` | `desc` |
| `xhs_note` | `title` | `desc`、`tag_list` |
| `zhihu_content` | `title` | `desc`、`content_text` |
| `tieba_note` | `title` | `desc` |
| `weibo_note` | 空 | `content` |
| 各平台评论表 | 空 | `content` |
| `daily_news` | `title` | 标题回退；现有表未提供正文检索字段 |

如果某个部署中的表缺少可选正文列，沿用现有表列探测能力或对应查询
配置，不得因为可选字段缺失导致整个平台查询失败。

## 查询链路覆盖

所有创建 `QueryResult` 的生产路径必须写入相同的字段契约：

- `search_hot_content`
- `search_topic_globally`
- `search_topic_by_date`
- `search_topic_realtime` 的父内容和评论
- `get_comments_for_topic`
- `search_topic_on_platform`

`search_hot_content` 当前 UNION 查询只投影一个 `title` 别名。该查询需要
以相同列数额外投影 `content` 别名，使每个平台能够返回对应正文；这只是
SELECT 投影调整，不是数据库 DDL。

实时父内容已经会组合标题和正文，但也必须分别填入 `QueryResult.title`
和 `QueryResult.content`，避免再次退化成单一兼容字段。评论记录保持标题
为空、正文为评论内容。

## Agent 消费规则

Insight 初始搜索和反思搜索的结果映射统一为：

```python
title = result.title or result.title_or_content
content = result.content or result.title_or_content
```

写入 `search_history` 和传给 `evidence_sources` 的都是这两个字段。不得再把
`title_or_content` 同时复制成标题和正文。

情感分析输入使用：

```python
result.content or result.title_or_content
```

主题过滤器已经读取 `title_or_content`、`title` 和 `content`，新增字段后
无需改变匹配语义，但需要回归测试正文中的主题词能够保留该结果。

旧的轻量展示、日志预览、URL 缺失时去重继续使用
`title_or_content`，保持现有行为和输出长度特征。

## 数据流

```text
MediaCrawler 现有数据库字段
    -> InsightEngine/tools/search.py 结构化提取
    -> QueryResult(title_or_content, title, content)
    -> InsightEngine/agent.py 初始搜索或反思搜索
    -> Search(title, content) / evidence_sources
    -> EvidencePack
    -> EvidenceGuard
    -> 总结与报告
```

完整正文只沿这条 Insight 内部链路传递。无需修改 MCP 请求、异步任务参数
或数据库 schema。

## 兼容性与错误处理

- 旧代码构造 `QueryResult` 时不传新字段仍可运行。
- 正文为空时回退到标题，行为不比当前实现更差。
- 可选平台字段缺失时跳过该字段，不制造字符串 `"None"`。
- 正文字段完全相同时只保留一次，避免 prompt 和证据目录重复。
- EvidenceGuard 继续对缺少证据、错误引用和数字不匹配执行失败关闭。
- 不允许使用 `source_keyword` 填补正文，否则会重新引入查询词证据污染。

## 测试设计

实施必须先增加失败测试，再修改生产代码。

1. `QueryResult` 旧构造兼容：只传原有必填字段仍成功。
2. 全局搜索：记录同时有标题和描述时，两者分别保留。
3. 日期搜索和平台搜索：不得沿用只取第一个非空字段的行为。
4. 热门搜索：UNION 投影同时返回标题和正文。
5. 实时父内容和评论：分别得到正确的 `title`、`content`。
6. 初始搜索映射：EvidenceGuard 看到完整正文，不是复制标题。
7. 反思搜索映射：与初始搜索遵循相同契约。
8. 状态 JSON 往返：`Search.title/content` 不丢失且无需新 schema 字段。
9. 主题过滤：主题只出现在正文时，结果仍可保留。
10. 情感分析：优先分析完整正文，正文缺失时兼容回退。
11. 溯源隔离：`source_keyword` 不出现在 `content` 中。
12. EvidenceGuard 回归：无证结论仍被拒绝，不能因为本次改动放宽。

完成定向测试后，运行现有 Insight EvidenceGuard、主题过滤、实时查询和
完整测试集，确认没有跨引擎回归。

## 验收标准

- 含标题和正文的平台记录在 `QueryResult` 与 `Search` 中都保留两者。
- 初始总结和反思总结使用同一份完整证据字段。
- 情感分析优先使用正文。
- 现有 `title_or_content` 调用无需修改即可继续运行。
- 不产生数据库迁移、MCP schema 修改或 QueryEngine 文件修改。
- EvidenceGuard 的失败关闭测试继续通过。
