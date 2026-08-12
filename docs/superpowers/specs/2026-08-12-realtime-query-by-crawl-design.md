# Realtime Query By Crawl Design

## Goal

让 InsightEngine 的实时分析只读取本次 MindSpider 抓取产生或更新的主题证据，不再把帖子发布日期限制为当天；同时纳入本轮相关父内容下的评论，即使评论正文没有重复主题词。

## Root Cause

实时预取已经返回 `started_at`、`finished_at`、`keywords` 和 `platforms`，但 `InsightEngine.agent.DeepSearchAgent` 当前只把 `fresh_start_date/fresh_end_date` 转换为 `search_topic_by_date`。该工具按内容的公开发布时间过滤，因此抓取到的历史帖子会被排除。评论表也没有统一的 `source_keyword`，单独按评论正文搜索会漏掉不重复主题词的反馈。

## Chosen Design

新增 `MediaCrawlerDB.search_topic_realtime`，由 InsightEngine 初次搜索和反思搜索在实时预取启用时调用。普通历史搜索工具的行为保持不变。

### Query Contract

实时查询接收：

- `topic`：不可变主题锚点；
- `crawl_started_at`：本轮预取开始时间；
- `crawl_finished_at`：本轮预取结束时间；
- `crawl_keywords`：MindSpider 实际下发的关键词；
- `platforms`：本轮启用的平台；
- `limit_per_table`：每个内容表的上限。

查询窗口使用采集时间而不是公开发布时间：

1. 将 ISO 时间转换为 Unix 秒/毫秒或微博日期时间格式；
2. 内容表优先使用 `last_modify_ts`，覆盖新增和本轮重新抓取的既有记录；
3. 若表包含 `source_keyword`，同时允许本轮关键词命中作为回退条件；
4. 关键词回退仍经过主题锚定过滤，不能只因关键词字符串相似就绕过主题过滤；
5. 元数据缺失、时间格式非法或平台不在白名单时返回空的 `DBResponse`，不能回退到历史全库搜索。

### Parent/Comment Association

每个平台维护内容表到评论表及父 ID 的显式映射：

- Bilibili：`video_id` -> `video_id`；
- Douyin：`aweme_id` -> `aweme_id`；
- Kuaishou：`video_id` -> `video_id`；
- Weibo：`note_id` -> `note_id`；
- Xiaohongshu：`note_id` -> `note_id`；
- Zhihu：`content_id` -> `content_id`；
- Tieba：`note_id` -> `note_id`。

先筛选本轮匹配的父内容，再用父 ID 查询评论。评论必须满足本轮 `last_modify_ts` 窗口，并继承父内容的 `source_keyword`、平台和父内容 URL 信息；评论正文不需要再次包含主题词。父内容没有命中时，不得把孤立评论纳入结果。

### InsightEngine Flow

`DeepSearchAgent` 增加一个只读的实时查询上下文构造器，从 `state.realtime_prefetch` 传递上述字段。初搜和反思搜索在实时模式下直接选择 `search_topic_realtime`，不再改写为 `search_topic_by_date`，也不再设置 `realtime_fallback_global`。非实时模式和用户明确选择的日期工具保持原行为。

实时查询结果仍经过现有去重、主题过滤、平台均衡和证据守卫。结果为空时保留空证据状态，由现有实时报告保护逻辑终止报告，不生成无依据结论。

## Error Handling

- 单个平台表缺失或字段不完整：记录结构化警告并跳过该平台，其他平台继续；
- 数据库查询失败：返回带错误信息的 `DBResponse`，不调用全局历史搜索兜底；
- 预取部分失败：只查询成功平台，失败平台不泄漏旧数据；
- 关联评论查询失败：保留父内容证据，记录评论查询错误；
- 所有实时查询日志包含时间窗口、关键词数量、平台和父/评论计数，便于审计。

## Tests

新增/更新测试覆盖：

1. 历史发布日期但本轮 `last_modify_ts` 命中的内容会返回；
2. `source_keyword` 命中但公开发布时间早于当天的内容会返回；
3. 时间窗口外和关键词不匹配的内容会被排除；
4. 评论正文不含主题词但父内容命中时会返回；
5. 无父内容的孤立评论会被排除；
6. wb、zhihu、bili、xhs、dy 的父 ID 映射不会串平台；
7. Insight 初搜和反思在实时模式都调用实时工具，非实时模式仍调用原工具；
8. 实时查询无证据时不会触发全局历史兜底或保存报告；
9. 现有日期搜索、全局搜索和主题锚定测试保持通过。

## Scope and Compatibility

本次不修改 MindSpider 数据表、不读取既有 Insight 报告、不改变登录和爬虫流程。只修改 `InsightEngine/tools/search.py`、`InsightEngine/agent.py` 及相关测试；必要的查询辅助函数放在 `InsightEngine/tools` 现有模块中，避免新增跨层抽象。
