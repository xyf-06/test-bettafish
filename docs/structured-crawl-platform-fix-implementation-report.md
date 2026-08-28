# BettaFish 五平台结构化抓取问题修复实施报告

**报告日期：** 2026-08-13  
**项目工作树：** `E:\BETTAFISH_SSH_4090_RTC\.worktrees\structured-crawl-mcp`  
**工作分支：** `feat/structured-crawl-mcp`  
**验收主题：** `人工智能`  
**范围：** 微博、知乎、哔哩哔哩、小红书、抖音；PostgreSQL 按要求跳过

## 1. 报告目的

本报告记录五平台实时抓取验收中出现的登录、空结果、平台风控和错误分类问题，说明已经实施的修复、验证证据、尚未完成的工作，以及后续实施顺序和回滚边界。

报告严格区分以下四类状态：

- 已完成并有测试或运行证据；
- 已修改但尚未重新进行真实平台验证；
- 计划实施但尚未开始；
- 验收前置步骤已执行，但在创建抓取任务前被环境兼容问题中止。

## 2. 当前结果

这些问题不是统一的“登录失败”。最近一次真实验收结果如下：

| 平台 | 最近一次真实状态 | 结论 |
|---|---|---|
| 知乎 | `completed`，MySQL 回读 1 条证据 | 通过 |
| 哔哩哔哩 | `completed`，MySQL 回读 1 条证据 | 通过 |
| 微博 | `authenticated`，搜索接口返回空 | 登录成功，但本次结果为空 |
| 抖音 | `authenticated`，搜索接口返回空 | 登录成功，但本次结果为空 |
| 小红书 | 平台返回 461/471 验证响应 | 需要人工验证或等待风控解除 |

最近一次验收标识：

- `job_id`: `job_8666eaf912e94455908c71cc3e8dd414`
- `crawl_id`: `crawl_3f53d824f57b426897e581f241724fda`
- 总状态：`partial_success`
- 五个平台子进程账本状态：全部 `exited`
- 对应 PID：验收结束后均已不存在
- 结果文件：`.bettafish/acceptance/five-platform-crawl_3f53d824f57b426897e581f241724fda.json`

## 3. 根因分析

### 3.1 微博

微博搜索接口返回业务层空结果：

```text
ok=0
data.cards=[]
```

原客户端把所有 `ok=0` 都转换成 `DataFetchError`，导致“没有可用搜索结果”被错误升级为爬虫进程失败。实际根因是错误分类过于粗糙，而不是已经证实的登录失效；登录探测和 Cookie 更新均已执行。

### 3.2 抖音

抖音登录态探测为 `authenticated`，但搜索 API 没有产生可保存内容。现有证据不足以确定是主题真实为空、平台软限制还是解析器失配，可能原因包括：

- API 参数、签名或设备字段不再匹配；
- 响应结构变化，解析器读取了错误字段；
- 平台对自动化 API 请求返回空列表；
- 真实搜索结果确实为空。

因此必须增加脱敏响应结构摘要和一次受限浏览器交叉验证，不能把空列表直接写成“平台没有讨论”。

### 3.3 小红书

小红书返回 461/471 验证类状态，表示平台要求额外验证或触发风控。此前客户端强制读取：

```python
response.headers["Verifytype"]
response.headers["Verifyuuid"]
```

当平台不返回这些可选响应头时，程序抛出 `KeyError`，掩盖真实的验证码/风控原因。另外，签名函数曾把完整 `XYS_` 签名打印到标准输出，存在敏感信息进入日志的风险。

## 4. 已实施修改

### 4.1 微博空结果分类

文件：

- `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/weibo/client.py`

已实施：

- 只对微博搜索端点识别 `data.cards == []`；
- 将其作为结构化空结果返回；
- 不再把该情况抛成进程异常。

真实重跑已经证明该修复生效：微博状态从 `CRAWLER_PROCESS_FAILED` 变为 `empty`。

### 4.2 小红书登录态和风控分类

文件：

- `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/xhs/client.py`
- `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/xhs/core.py`
- `MindSpider/DeepSentimentCrawling/MediaCrawler/tools/session_probe.py`

已实施：

- API 探测异常时，页面明确显示登录控件才判定未登录；
- 页面无登录控件但 API 异常时，不再伪造为未登录；
- 461/471 响应头改为安全读取；
- 缺失响应头时返回稳定的验证错误，而不是 `KeyError`。

其中 461/471 错误分类修改已经通过本地回归测试，但修改后尚未再次进行小红书真实抓取验证。

### 4.3 小红书签名日志脱敏

文件：

- `MindSpider/DeepSentimentCrawling/MediaCrawler/media_platform/xhs/secsign.py`

已实施：

- 删除完整 `XYS_` 签名的 `print` 输出；
- 签名只作为函数返回值使用；
- 最近一次日志检查中 `XYS_` 行数为 0。

### 4.4 回归测试

新增或更新：

- `tests/test_platform_error_classification.py`
- `tests/test_xhs_login_probe.py`

覆盖行为：

- 微博搜索空卡片返回空结果；
- 小红书 API 异常且页面有登录控件时返回未登录；
- 小红书签名不写入标准输出；
- 小红书 461/471 缺少可选响应头时不产生 `KeyError`。

## 5. 测试和验收证据

### 5.1 本地聚焦测试

最新结果：

```text
269 passed（完整聚焦套件）
322 passed（完整 tests 套件）
0 failed
```

测试使用 Python 3.10.20，设置 `PYTHONDONTWRITEBYTECODE=1` 并禁用 pytest cache
和输出捕获。范围包括 QueryContract、结构化抓取契约、登录决策、后台执行器、
子进程结果协议、结构化 CLI、进程监督、证据迁移和回读、Windows Job Object、
五平台验收驱动、平台错误分类、会话同步和报告证据门禁。

仍存在但未导致失败的警告：

- 15 条第三方依赖弃用警告；
- 本地缓存协程退出时的既有 `RuntimeWarning`。

### 5.2 真实验收约束

- 每个平台最多 1 条公开内容；
- 不抓评论；
- 不抓媒体；
- 不执行点赞、关注或消息互动；
- 单平台最多 300 秒；
- 总任务最多 1800 秒。

真实结果：

```text
知乎       completed / database_verified=true
哔哩哔哩   completed / database_verified=true
微博       empty / authenticated
抖音       empty / authenticated
小红书     failed / verification response
```

因此五平台验收仍不能标记为全部通过。

### 5.3 2026-08-13 本轮唯一一次验收尝试

执行前置检查结果：

- MySQL `SELECT 1` 成功；
- 微博、知乎、哔哩哔哩、小红书、抖音五个目标站点均可建立 TLS 连接；
- Playwright 和 Chromium 可启动；
- 精确匹配当前工作树和 `structured_entry.py` 的旧所属进程数为 0。

本地测试通过后，按本报告限制调用了一次
`scripts/run_five_platform_acceptance.py`。调用在
`SqlAlchemyEvidenceRepository.initialize_schema()` 阶段中止，目标
MySQL/MariaDB 返回错误 1101：该版本不允许给 `TEXT source_url` 添加默认值。

该中止发生在创建 `crawl_id`、启动平台子进程或打开平台页面之前，因此：

- 没有新的 `job_id` 或 `crawl_id`；
- 五个平台均没有新的业务状态，不能写成 `pass`、`empty`、`failed` 或其他结果；
- 控制面仍为 3 个历史 crawl、15 个历史平台行和 15 个历史进程账本行；
- 验收目录仍只有原来的 3 份历史结果文件；
- 精确工作树检查确认活跃所属进程为 0。

已增加 MySQL/MariaDB 方言迁移：先添加可空 `TEXT`，再回填历史空值，最后改为
`NOT NULL`，不再生成 `TEXT DEFAULT`。迁移回归测试通过，目标数据库已实际完成
初始化，`job_id`、`query_keyword`、`fetch_source`、`source_url` 四个绑定列
均存在，且 `source_url` 为 `NOT NULL`。

由于本阶段明确限制只调用一次线上验收，本轮不自动发起第二次。修复后的五平台
逐平台真实结果仍需新的授权窗口，不能宣称已经完成。

## 6. 实施方案及执行状态

阶段一至阶段五已经按以下顺序完成代码实施和本地验证。阶段六已执行一次受限
验收调用，但在平台访问前因数据库兼容问题中止；兼容问题已修复，真实逐平台结果
仍待新的授权窗口。

### 阶段一：统一状态模型和错误码（已完成）

登录状态：

```text
authenticated
unauthenticated
indeterminate
verification_required
```

抓取状态：

```text
queued
running
completed
empty
rate_limited
verification_required
failed
timed_out
```

统一错误码：

```text
PLATFORM_UNAUTHENTICATED
PLATFORM_LOGIN_INDETERMINATE
PLATFORM_VERIFICATION_REQUIRED
PLATFORM_BUSINESS_EMPTY
PLATFORM_API_SOFT_BLOCK
PLATFORM_SCHEMA_CHANGED
PLATFORM_RATE_LIMITED
PLATFORM_NETWORK_ERROR
```

目的：先定义真实语义，避免后续平台代码继续把空结果、未登录、风控和结构变化映射成同一个 `failed`。

### 阶段二：升级控制面和证据模型（已完成）

修改：

- `mcp_server/crawl_job_store.py`
- `mcp_server/platform_status.py`
- `mcp_server/crawl_evidence.py`
- `mcp_server/sqlalchemy_evidence.py`
- `mcp_server/crawl_reports.py`

新增字段：

```text
fetch_state
fetch_source
response_class
probe_reason
last_successful_fetch_at
verification_required
```

每条证据必须绑定：

```text
crawl_id
job_id
contract_id
platform
query_keyword
fetch_source
fetched_at
source_url
```

只有 `accepted` 且具有原始来源的证据可以进入报告事实段落。

### 阶段三：统一登录和会话探测（已完成）

探测顺序：

```text
页面 URL 和可见性
  -> 登录控件
  -> Cookie 同步
  -> LocalStorage 同步
  -> 轻量 API 探测
  -> 组合判断
```

关键规则：

- API 搜索为空不能反推登录失败；
- 页面有登录控件才判定 `unauthenticated`；
- 验证码响应单独标记 `verification_required`；
- 页面和 API 都无法确认时标记 `indeterminate`。

### 阶段四：平台修复（已完成本地验证）

#### 微博

- 保留空结果分类修复；
- API 空结果时进行一次受限浏览器搜索验证；
- 浏览器和 API 都为空才标记可信空结果；
- 浏览器有结果但 API 为空时标记 `api_soft_block` 或 `schema_changed`。

#### 抖音

- 保存脱敏响应摘要，仅记录 HTTP 状态、顶层字段、类型和数量；
- 对已确认的响应结构进行白名单解析；
- API 空结果后执行一次浏览器交叉验证；
- 不对空列表、验证码或登录拦截无限重试；
- 未确认原因前禁止报告“抖音没有相关讨论”。

#### 小红书

- 将 461/471 标记为 `verification_required`；
- 暂停当前平台任务并保留浏览器；
- 允许用户完成验证码或登录；
- 完成后重新同步 Cookie 和 LocalStorage；
- 仅重新执行一次轻量探测，再决定是否继续。

### 阶段五：测试（已完成）

计划新增或扩展：

```text
tests/test_platform_state_model.py
tests/test_weibo_search_normalization.py
tests/test_douyin_response_parser.py
tests/test_xhs_verification_handling.py
tests/test_session_sync.py
tests/test_redacted_logging.py
```

必须覆盖：

- 登录成功但 API 为空；
- 登录成功但 API 被风控；
- 页面未登录但 API 探测异常；
- API 响应字段缺失；
- 空结果不抛进程异常；
- 461/471 不无限重试；
- 签名不写入日志；
- 平台之间状态相互隔离；
- 空结果不生成证据；
- 报告不引用无证据结论。

### 阶段六：真实验收（调用一次，未产生平台结果）

本地测试通过后，只进行一次同范围真实验收。结果必须逐平台标记：

```text
pass
empty
verification_required
unauthenticated
rate_limited
schema_changed
failed
timed_out
```

不得因为一个平台失败而修改其他平台状态，也不得把空结果写成平台事实结论。

## 7. 实施顺序及原因

```text
状态定义
  -> 数据库存储
  -> 登录探测
  -> 平台错误分类
  -> 证据和报告约束
  -> 自动化测试
  -> 一次真实验收
  -> 故障恢复和灰度回滚
```

原因：平台处理依赖统一状态语义，报告又依赖平台状态和证据绑定。若先修改平台或先真实重试，新的状态仍无法正确保存和解释，还会增加重复触发风控的风险。

## 8. 风险控制和回滚

### 8.1 风险控制

- 不把 Cookie、Token、签名或验证码标识写入命令行和日志；
- 不无限重试验证码、登录拦截和风控响应；
- 每个平台使用独立浏览器配置和进程账本；
- 每个平台最多保存 1 条公开内容；
- 所有真实验收禁用评论、媒体和互动行为；
- 真实抓取前先运行聚焦测试。

### 8.2 回滚流程

1. 停止发起新的真实验收任务；
2. 保留 `.bettafish` 中的运行证据和日志；
3. 记录当前 `crawl_id`、平台状态和进程清理结果；
4. 只回滚本次修改对应的提交，不使用工作树级强制重置；
5. 重新运行聚焦测试；
6. 确认控制面数据库和证据表仍可读取；
7. 再恢复灰度运行。

### 8.3 现存少量边界风险

以下问题不影响当前核心抓取链路的执行，但在后续规范化开发中需要补齐：

1. **小红书 461 人工验证恢复已完成本地实现，仍缺真实平台验证**

   当前代码可以识别并记录 `verification_required`，只有显式允许交互时才保留浏览器，
   完成人工处理后同步 Cookie 和 LocalStorage，并只执行一次轻量复探。相关回归测试
   已覆盖，但本轮验收在平台访问前中止，所以仍缺真实 461/471 恢复证据。

2. **数据库字段升级的历史数据兼容已完成**

   SQLite 和 SQLAlchemy 历史表迁移已有回归测试；MySQL/MariaDB 的 `TEXT` 列采用
   不含默认值的三步迁移。目标数据库已完成实际初始化。

3. **浏览器交叉校验的并发资源上限已实现**

   微博和抖音共享受全局上限约束的浏览器交叉校验入口，避免无界增加 Playwright
   页面和实例。真实并发压力仍属于后续灰度观测项。

4. **机器重启恢复和故障注入自动化尚未纳入本阶段**

   机器重启恢复、断网故障注入和自动化恢复属于后置优化项，不阻塞当前核心抓取验收。它们应在五平台正常链路完成后单独设计、授权和验收。

5. **修复后的五平台真实结果尚未产生**

   唯一一次验收调用在创建 crawl 前因 MySQL/MariaDB 迁移兼容问题中止。该问题已
   修复并在目标数据库验证，但再次访问真实平台需要新的授权窗口。

## 9. 当前结论

已经完成并验证：

- 统一登录状态、抓取状态和平台错误码，并保证平台状态相互隔离；
- 升级控制面和证据绑定，报告只接受当前任务、已接受且有原始来源的证据；
- 统一页面/API 登录探测、Cookie/LocalStorage 同步和有界交互恢复；
- 微博和抖音实现脱敏结构诊断及受限浏览器交叉校验；
- 小红书 461/471 不再无限重试，缺失响应头不再触发 `KeyError`；
- 子进程通过机器可读、严格校验且脱敏的结果协议传递平台分类；
- 空结果不生成证据，失败日志尾不再写入控制面错误字段；
- 五平台验收驱动固定关闭评论、媒体和互动，并验证所属进程清理；
- MySQL/MariaDB `TEXT` 历史迁移兼容问题已修复并在目标数据库验证；
- 新增数据库密码不再以字面量默认值进入代码；
- 聚焦 269 条、完整 322 条本地测试通过；
- tracked diff 新增行和 `.bettafish` 运行产物敏感扫描无实际凭据命中；
- 历史 `.bettafish` 日志和 SQLite 中的旧签名残留已原位脱敏，文件和任务记录保留；
- 最近一次有平台结果的历史验收仍为 `partial_success`，知乎和哔哩哔哩完成数据库证据回读。

尚未完成或需要单独授权：

- 修复后的五平台逐平台真实验收结果；
- 小红书风控修改后的真实平台验证；
- 故障注入；
- Windows 重启恢复；
- 灰度发布和回滚演练；
- 最终 Git 暂存、提交和合并。

当前代码、本地回归、脱敏检查和目标数据库迁移已经完成；由于唯一一次验收调用
未进入平台阶段，仍不能宣称五平台实时抓取全部完成。
