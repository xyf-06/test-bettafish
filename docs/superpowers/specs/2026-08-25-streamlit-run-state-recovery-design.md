# Streamlit 页面运行状态恢复设计

日期：2026-08-25

状态：用户已批准方案 B，待实施计划

## 1. 背景

Query、Media 和 Insight 三个 Streamlit 子应用只在 `execute_research()` 完成的同一次脚本运行中调用 `display_results()`。脚本发生普通 rerun 后，`auto_search_executed` 仍存在，因此不会重复分析，但也不会再次渲染已经完成的报告，页面退回 Agent 首页。

浏览器刷新或 Streamlit 进程重启后，`st.session_state` 会丢失。当前系统没有按任务身份恢复报告的持久化索引；若直接扫描目录选择“最新报告”，并发任务和同主题重复运行可能恢复错误文件。

本设计只解决三个 Engine 的页面显示、幂等执行和已完成报告恢复。ReportEngine 的结构化分章节改造、Media 中断任务续跑、跨进程后台执行器不属于本次范围。

## 2. 已确认目标

1. 普通 Streamlit rerun 后直接重新显示已完成报告；
2. 浏览器刷新或 Streamlit 重启后，按同一个 `run_id` 精确恢复已完成报告；
3. 同一 `run_id` 不重复调用模型；
4. 新任务使用新 `run_id`，不会继承旧任务页面状态；
5. 禁止通过目录中“最新报告”进行恢复；
6. Query、Media、Insight 共用一套运行清单和恢复逻辑；
7. 清单不保存 API Key、数据库密码、完整提示词或额外证据正文；
8. 页面恢复失败时明确显示原因，不静默重新分析。

## 3. 非目标

- 不自动续跑被 rerun 中断的段落循环；
- 不把当前同步 Streamlit 分析迁移到独立任务队列；
- 不修改 ReportEngine 的 HTML 生成主路径；
- 不用历史文件猜测一个缺失 `run_id` 对应的报告；
- 不让同一 `run_id` 在多个 Engine 之间共享可变 JSON 文件；
- 不解决 Media 模型输出截断或 JSON 解析问题。

运行中任务若因 rerun 或进程退出而中断，恢复页面显示“任务已中断，需要显式重试”。重试必须生成新 `run_id`，不能用同一任务身份从头重复调用模型。

## 4. 方案选择

采用 `st.session_state + run_id + 每 Engine 独立磁盘清单`。

未采用方案：

1. **仅使用 `st.session_state`**：能解决普通 rerun，但浏览器刷新和进程重启后无法恢复；
2. **浏览器 localStorage 保存报告正文**：浏览器绑定、内容重复且无法成为后端可信状态；
3. **扫描输出目录选择最新文件**：无法证明文件属于当前任务，存在串任务风险；
4. **三个 Engine 共写一个任务 JSON**：多进程并发写入需要额外锁和合并协议，首版没有必要。

## 5. 总体架构

```text
主页面开始搜索
    -> 生成 run_id
    -> 把 run_id 和 query 写入主页面 URL
    -> 三个 iframe 接收 query + auto_search=true + run_id

每个 Streamlit Engine
    -> 校验 run_id
    -> 查询 session_state 中该 run_id 的视图状态
    -> 查询 .bettafish/runs/<run_id>/<engine>.json
    -> 已完成：校验并恢复报告
    -> 当前会话正在执行：继续当前同步调用
    -> 磁盘清单为 running/failed：显示状态，不自动重跑
    -> 不存在且 auto_search=true：创建清单并开始一次分析
```

共享模块计划放在：

```text
SingleEngineApp/run_state.py
```

它不能导入 Streamlit，也不能导入具体 Engine Agent。共享模块只负责合同、路径、摘要、原子清单写入和恢复校验，便于纯单元测试。

## 6. run_id 合同

主页面为每次点击“搜索”生成一次唯一 ID：

```text
YYYYMMDD_HHMMSS_<随机十六进制>
```

浏览器优先使用 `crypto.randomUUID()` 生成随机部分，并提供无该 API 时的安全回退。`run_id` 仅允许 ASCII 字母、数字、下划线和连字符，长度限制为 8 至 80 个字符。

主页面搜索 URL：

```text
http://<host>:8501?query=<encoded>&auto_search=true&run_id=<encoded>
```

主页面同时使用 `history.replaceState()` 把 `run_id` 和 `query` 写入自身 URL。浏览器刷新后，预加载 iframe 使用：

```text
?query=<encoded>&auto_search=false&run_id=<encoded>
```

`auto_search=false` 表示只恢复，不允许因为刷新而开始新分析。

## 7. 磁盘清单

运行目录使用现有已忽略路径：

```text
.bettafish/runs/<run_id>/query.json
.bettafish/runs/<run_id>/media.json
.bettafish/runs/<run_id>/insight.json
```

每个文件由对应 Engine 独占写入，避免三进程并发覆盖。

清单 schema：

```json
{
  "schema_version": 1,
  "run_id": "20260825_101447_a83f2c",
  "engine": "query",
  "query": "分析麦当劳八月新品内容以及大众反馈情况",
  "status": "completed",
  "completed_paragraphs": 5,
  "total_paragraphs": 5,
  "report_path": "query_engine_streamlit_reports/deep_search_report_xxx.md",
  "state_path": "query_engine_streamlit_reports/state_xxx.json",
  "content_digest": "sha256-hex",
  "error_code": "",
  "error_message": "",
  "created_at": "2026-08-25T10:14:47+08:00",
  "updated_at": "2026-08-25T10:18:42+08:00"
}
```

状态限定为：

- `running`：当前同步脚本正在执行；
- `completed`：报告和 State 文件均已保存并通过校验；
- `failed`：分析明确失败；

清单采用同目录临时文件、UTF-8 二进制写入、flush、fsync 和 `os.replace`。读取必须使用严格 JSON schema，不兼容的版本明确失败。

## 8. 路径与内容校验

恢复 `completed` 清单时必须全部满足：

1. `run_id`、`engine` 和当前 URL 一致；
2. 清单中的 `query` 与当前查询一致；
3. `report_path` 位于该 Engine 的固定输出目录内；
4. `state_path` 位于同一固定输出目录内；
5. 两个路径均为普通文件，不接受目录或越界路径；
6. 报告 UTF-8 可解码且非空；
7. 报告字节 SHA-256 与 `content_digest` 一致；
8. State JSON 可由对应 Engine 的 `State.load_from_file()` 加载；
9. State 的 query、`is_completed` 和 `final_report` 与报告一致。

任何条件失败都不能退回“最新文件”。页面显示稳定错误码，例如：

- `RUN_MANIFEST_NOT_FOUND`
- `RUN_MANIFEST_INVALID`
- `RUN_REPORT_MISSING`
- `RUN_REPORT_DIGEST_MISMATCH`
- `RUN_STATE_INVALID`
- `RUN_INCOMPLETE`

## 9. Streamlit 会话状态

状态键按任务隔离：

```python
execution_key = f"auto_search_executed:{run_id}"
view_key = f"engine_run_view:{run_id}"
```

`view_key` 保存当前会话需要显示的最小状态：

```text
run_id
query
status
report_content
loaded_state
report_path
error_code
```

不依赖全局 `st.session_state.agent` 恢复页面。`display_results()` 改为接收 Engine `State` 和报告文本；当前运行完成时传入 `agent.state`，磁盘恢复时传入 `State.load_from_file()` 的结果。

每次 `main()` 均执行统一决策：

```text
若 session 中有 completed 视图 -> 显示
否则若磁盘清单为 completed -> 校验、装载、写 session、显示
否则若同 run_id 已执行 -> 显示 running/failed，不重复执行
否则若 auto_search=true -> 标记执行键、创建 running 清单、执行一次
否则 -> 只显示等待或恢复错误
```

生成完成后先保存报告和 State，再写 `completed` 清单，最后更新 session。清单写入失败时报告仍保留，但页面不得把任务声明为可恢复完成。

## 10. 三 Engine 适配

三个 Streamlit 应用共享相同控制流，只保留以下差异：

- Engine 名称和输出目录；
- Settings 构造；
- 具体 Agent 分析调用；
- 具体 `State` 类型；
- 页面标题文字。

Query、Media 和 Insight 的 `_save_report()` 统一返回：

```python
{
    "report_path": "...",
    "state_path": "...",
}
```

同时保留各自现有保存行为。不得通过保存后扫描目录推断路径。

Insight 当前 `agent.research(query)` 已包含结构生成、逐段研究、最终报告和可选保存。Insight Streamlit 改为调用 `agent.research(query, save_report=False)` 取得报告，然后统一调用一次 `_save_report()` 获取精确路径；删除其后重复的逐段循环和第二次最终报告生成。Query 和 Media 保持现有手动逐段流程。

## 11. 主页面行为

修改 `templates/index.html`：

1. 点击搜索时生成新 `run_id`；
2. 把 `run_id/query` 写入主页面 URL；
3. 三个 Engine iframe 接收相同 `run_id`；
4. 页面刷新时从自身 URL 恢复当前运行上下文；
5. 预加载 iframe 使用 `auto_search=false`，只允许恢复；
6. 新搜索必须生成新 `run_id` 并清理旧的报告预览和前端轮询状态；
7. 切换 Engine 仅显示/隐藏已有 iframe，不改 iframe URL。

前端不保存报告正文，也不负责判断 Engine 清单可信性。

## 12. 错误与中断处理

- 分析异常：写 `failed` 清单并在当前页面显示短错误；
- 普通 rerun：从同一 session 视图或 completed 清单恢复；
- 浏览器刷新：从主 URL 中的 `run_id` 恢复三个 iframe；
- 进程重启：completed 任务从磁盘恢复；running 清单显示“任务未完成，需要显式重试”，不自动改变历史状态；
- 清单损坏：显示错误，不重新运行、不加载其他报告；
- 报告摘要不一致：拒绝显示并记录稳定错误码；
- 新 run_id：创建全新 session 命名空间，不删除旧任务清单。

首版不尝试判断一个遗留 `running` 清单对应的旧调用是否仍活跃，也不自动恢复未完成段落，因为当前 Agent 状态没有可证明幂等的章节级检查点和后台任务所有权合同。用户显式重试时创建新 `run_id`。

## 13. 测试策略

实施严格先写失败测试。

### 13.1 共享清单

- run_id 合法性和路径穿越拒绝；
- 三 Engine 清单路径互不冲突；
- 原子写入和 JSON schema round-trip；
- completed 缺少路径或摘要时拒绝；
- 报告路径越界、缺失、摘要不符时拒绝；
- 不存在清单时不扫描输出目录；
- State query 或完成状态不一致时拒绝。

### 13.2 Streamlit 控制流

- 完成后普通 rerun 仍显示且不重新分析；
- 同一 run_id 只执行一次；
- 新 run_id 使用新执行键和视图状态；
- completed 清单可在空 session 中恢复；
- running/failed 清单不会触发隐式重跑；
- 三个应用使用同一共享决策函数。

### 13.3 主页面

- 搜索 URL 同时包含 query、`auto_search=true` 和同一 run_id；
- 主页面 URL 持久化 run_id/query；
- 刷新预加载 URL 使用 `auto_search=false`；
- 新搜索生成不同 run_id；
- 切换标签不重建 iframe。

### 13.4 浏览器验收

在 Query、Media、Insight 各使用一个小型已完成 fixture：

1. 首次显示报告；
2. 触发 Streamlit rerun，报告仍显示；
3. 刷新主页面，三个 iframe 恢复同一 run_id；
4. 确认模型调用计数没有增加；
5. 发起新 run_id，旧报告不出现在新页面；
6. 篡改摘要后报告被拒绝而不是加载其他文件。

## 14. 预计文件范围

新增：

- `SingleEngineApp/run_state.py`
- 页面恢复专用测试和 fixture

修改：

- `SingleEngineApp/query_engine_streamlit_app.py`
- `SingleEngineApp/media_engine_streamlit_app.py`
- `SingleEngineApp/insight_engine_streamlit_app.py`
- `QueryEngine/agent.py`
- `MediaEngine/agent.py`
- `InsightEngine/agent.py`
- `templates/index.html`

三个 Agent 的 `_save_report()` 只增加返回路径合同，不改变文件名和报告内容。

## 15. 验收标准

- 已完成报告在普通 rerun 后继续显示；
- 浏览器刷新和 Streamlit 重启后按 run_id 恢复；
- 同一 run_id 的模型入口调用次数不增加；
- 新 run_id 不显示旧报告；
- 恢复只使用清单绑定路径，不使用 glob 或“最新文件”；
- 三 Engine 共享同一清单合同和恢复决策；
- 报告、State、query、engine、run_id 和摘要全部一致；
- 中断任务明确显示且不自动重跑；
- 清单写入具备原子性；
- 单元测试、相关回归、Python 编译、前端静态检查和浏览器验收通过。
