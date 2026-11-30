# 项目状态交接文档

> 用途：开启新一轮对话时，先读这份文档即可恢复上下文，无需翻历史对话。
> 更新时间：2026-11-29（tool calling 收敛为唯一主链路）
> 当前 HEAD：见第 3 节最新一行

---

## 0. 协作方式（必须遵守）

- **先讲清楚再动手**：改什么、为什么、改成什么样，一次一小步。用户明确反馈过"一口气全做完，概念没建立"。
- 用户说"开始/提交/做吧"才动手；否则只讲解、只分析。
- 回答要短、分点、一眼看懂。
- 用户最终目标：**项目做完后写进简历，作为 AI 产品经理代表作**。但节奏是"先做出来，再讲简历"，简历话题等用户主动提。

---

## 1. 项目是什么

复刻自 `liuchaoqi-7/DA_Multi_Agent_Workflow`（电商数据中台 + n8n 多 Agent）。当前 rebuild 已建成一个**可运行的电商数据智能分析平台**：

- 自然语言问数（Text2SQL）→ 人工审批 → 数仓查询 → 报告生成 → QA 质检闭环
- 数仓分层 ODS/DWD/DIM/DWS/ADS，中文表头字段
- 7 个 Agent + 手写状态机（非 LangGraph）
- 企业治理：元数据字典、权限、入口、审计、RAG、导出
- FastAPI + React 运维台 + APScheduler 定时 ETL

**Git 仓库**：`https://github.com/wuh50802-boop/da-multi-agent-analytics`
**项目路径**：`D:/AI_Projects/DA_Multi_Agent_Workflow_rebuild`
**环境**：必须用项目虚拟环境 `.venv/Scripts/python.exe`（系统 Python 缺依赖）

---

## 2. 当前架构（已全部落地并验证）

### 2.1 数据链路

```
mock API → ODS → DWD → DIM → DWS → ADS
```

| 层 | 表 | 行数（实测） |
|---|---|---|
| ODS | `ods_orders_raw` | 1000 |
| DWD | `dwd_orders` | 1000 |
| DIM | `dim_product` / `dim_kol` | 24 / 36 |
| DWS | `dws_kol_daily` | 612 |
| ADS | `ads_kol_rank` | 69 |

- `main.py:run_etl()` 一键跑全链路，**末尾自动同步元数据字典**（A 方案），同步失败不阻断 ETL；健康检查里看 `scheduler.last_run.stats.metadata_fields`。
- 写入幂等：`ON DUPLICATE KEY UPDATE`，连跑行数稳定。
- 采集框架：`src/etl/collector.py`（BaseCollector / MockAPICollector / DouDianCollector 骨架），本地 `mock_api_server.py` 模拟开放平台，Bearer 鉴权 + 分页。

**增量采集（水位线，2026-11-30 落地）**

分层位置：`collector`（无状态、只认时间范围）→ `api_client`（算窗口，用 `watermark` 表）→ `main.run_etl`（落库成功后才推进）。

| 场景 | 窗口起点 | 实测 |
|---|---|---|
| 无水位线（首次） | 不限（全量） | 1000 条，0.97s |
| 有水位线 | 水位线 − 1 天 | 46 条，0.71s（ODS/DWD 仍 1000 行） |
| 人工回拨到 11-20 | 11-19 起 | 289 条，水位线自动回到 11-26 |

- 表 `sys_sync_state`（`source` + `platform` 唯一键），字段含 `last_sync_time` / 上次窗口 / 上次条数 / 上次运行时间。
- **推进时机**：只在 ETL 全流程成功后调用 `save_watermark()`。fetch 成功 ≠ 落库成功，采集后就推进会导致 DWD 失败时永久丢数。
- **回看 1 天**（`COLLECT_LOOKBACK_DAYS`）：订单 T+1 会有退款/结算变更，窗口重叠部分靠唯一键幂等覆盖。
- **不后退**：`next_watermark = max(旧水位线, 本次最大提交时间)`，没拉到新数据就保持不动。
- **人工补数**：直接 `UPDATE sys_sync_state SET last_sync_time='...'` 回拨即可，或 `fetch_data(start_time=...)` 走 manual 模式（manual 不改窗口决策之外的任何状态）。
- 前端「数据接入」页新增「增量水位线」卡片，「最近运行」表新增「采集」列（增量 N 条 / 全量 N 条）。
- 顺带修复：`start_mock_server()` 改为端口已有健康实例时直接复用，解决「后端已起 mock API 时命令行再跑 ETL 端口冲突启动超时」。

### 2.2 Agent 体系（8 个角色 + 手写状态机）

| Agent | 文件 | 作用 |
|---|---|---|
| supervisor | `src/agents/supervisor.py` | 路由（sql/analysis/chat/clarification/reject）+ 问题补全 |
| analysis_planner_agent | `.../analysis_planner_agent.py` | 分析规划（目标/指标/维度/策略） |
| **knowledge_agent** | `.../knowledge_agent.py` | 业务口径检索，作为 `search_business_docs` 工具的后端 |
| sql_agent | `.../sql_agent.py` | Text2SQL，**固定走 tool calling 主链路** |
| report_agent | `.../report_agent.py` | 报告生成，支持 QA 返工意见注入 |
| qa_agent | `.../qa_agent.py` | 质检，不通过触发返工（最多 2 次） |
| chat_agent / clarification_agent | `src/agents/` | 闲聊 / 澄清 |

- 编排：`src/core/workflow.py` 手写状态机，**不走 LangGraph**。含租约心跳、断点续跑（`run_step` 复用已完成步骤）、人工审批门禁、预算检查、审计。
- 三个能力缺口**本轮已补齐**：
  1. **上下文管理**（`src/core/context_manager.py`）：字符截断 → token 估算预算（3000）+ 分层裁剪，优先级：当前任务 > 业务口径 > 对话 > 历史任务。
  2. **RAG 接入方式（2026-11-29 改为按需检索）**：不再预跑检索、不再注入 prompt。业务口径由模型在生成 SQL 时按需调用 `search_business_docs` 工具获取（内部走 `knowledge_agent.retrieve_business_context` → hybrid 检索 → 失败降级空列表）。`knowledge_retrieval` 工作流步骤与 `state["knowledge"]` 字段已移除。原因：预注入让工具永远不被触发，且表结构/口径一变就要改代码。
  3. **Tool calling**（`src/tools/`）：LangChain `ChatOpenAI` 指向 DeepSeek（OpenAI 兼容），`bind_tools` 绑定 3 个只读工具（查 Schema / 查字典 / RAG 检索）。**执行类工具刻意不暴露**，审批门禁不受影响。DeepSeek 真实 tool calling 已验证通过。
     - **2026-11-29 收敛为唯一主链路**：删除 sql_agent 的 if/else 双模，统一走 `chat_with_tools`。`ENABLE_TOOL_CALLING` 语义从「模式开关」改为「链路故障时的可回滚降级开关」（默认 true，置 false 才回退原生 `chat_with_deepseek`）。
     - 补两道防御：① `chat_with_tools` 轮次耗尽时不再返回提示语，改由 `_force_final_answer()` 换**不绑工具**的模型强制收敛出 SQL；② `sql_executor.extract_sql()` 从 markdown 代码块/说明文字中提取第一条 SELECT，避免说明文字直接进 `validate_sql` 被拒。
     - **2026-11-29 清空 prompt 预置信息**：删除 `sql_generator.py` 里 6 张表的硬编码字段清单、删除 `sql_agent.py` 的动态 Schema 替换与业务口径拼接，改为 `# Tools` 行动指引。Prompt 现在只剩角色、指标规则、反引号约束、输出格式。`MAX_TOOL_ROUNDS` 4→6。**表结构与口径完全由模型运行时动态获取**，DDL 变更或新上传口径文档均无需改 Prompt。

**多轮对话链路（2026-11-30 完善）**

```
用户提问 → 读会话最近 20 条（AI 回复压成 200 字摘要）
        + 读历史任务摘要（关键词筛 5 条）
        → Supervisor 改写为 resolved_question → 后续步骤只看这一句
```

多轮只有「改写」这一个入口，所以这块的质量直接决定追问能不能接住。三个改动：

1. **上下文瘦身**：`retrieve_recent_messages` 对 assistant 消息截断到 200 字（`assistant_max_chars`）。实测最长的多轮会话 2412 字 / 2153 token → 1012 字 / 857 token，降 60%。原因：AI 回复平均 1042 字、最长 3361 字，单条就能吃掉 3000 token 预算的大半，而 `limit_context_size` 超预算先裁 messages——用户的提问反而被挤掉。对话上下文的职责是理解指代，不是复述数据，具体数字由 SQL 重查。
2. **全状态回写**：`task_service.record_assistant_reply()` 统一处理，completed / awaiting_approval / failed / rejected / budget_exceeded / execution_lost 六种终态都写 assistant 消息。原来只在 completed 时写，20 轮对话在库里消失，用户追问「刚才为什么失败」时模型无从下手。现在一轮审批制任务会在对话里留两条：先「已生成 SQL 等待审批」，后「执行结果」。
3. **路由格式防御**：`supervisor.route_task` 抽出 `_parse_routing_response()`，兼容模型把 JSON 包成数组、字段写成列表；解析失败时携带纠错提示重试一次。原来 `json.loads` 后直接 `.get`，模型返回数组就 `AttributeError: 'list' object has no attribute 'get'`，整个任务 failed——对话越长越容易触发。

前端 `AgentsPage` 在 AI 气泡上方展示「理解为：<resolved_question>」（与原始问题不同时才显示），让用户能立刻发现指代理解错了，而不是等到答案不对才怀疑数据。

### 2.3 企业治理（`src/governance/`）

| 模块 | 触发方式 |
|---|---|
| 元数据字典 | `POST /admin/metadata/sync` 手动 + ETL 末尾自动 |
| ETL 运维 | `POST /admin/etl/run` 手动 + 每日 02:00 定时（共用同一把锁与审计） |
| 入口治理 | 每次 `/chat` 创建任务前自动 |
| 权限治理 | SQL 执行前自动（敏感字段/回溯天数） |
| 分析治理 | SQL 生成前自动（规划 + 空结果友好提示） |
| RAG | 上传/列出/检索/重建走管理端点；工作流检索自动 |
| 审计 | 全链路 `trace_id` 串联 |
| 导出 | `GET /tasks/{id}/export`（CSV 带 BOM） |

RAG 技术栈：BM25（jieba）+ Chroma 持久化向量 DB + `bge-small-zh-v1.5` 语义向量（fastembed，模型缓存在 `data/fastembed_cache/`，离线可加载）+ RRF 混合检索。

文档入口两条：

- `POST /admin/rag/documents`：JSON（title + content），用于粘贴文本。
- `POST /admin/rag/documents/upload`：multipart 文件上传，支持 `.docx` / `.txt` / `.md`，单文件 10MB、单篇 20 万字上限。解析器 `src/governance/document_parser.py` 按 body 顺序抽取段落与表格（表格转成 `单元格 | 单元格`），`.doc` 旧格式会返回明确提示要求另存为 `.docx`。

### 2.4 调度与服务

- `src/service/scheduler.py`：APScheduler 每天 02:00（Asia/Shanghai）跑 ETL，`misfire_grace_time=3600`；执行入口统一走 `etl_service.run_etl_guarded()`，与手动触发共用一把非阻塞锁，并把每次结果写审计（`event_type=etl`），服务重启后历史仍可查。
- ETL 运维端点：
  - `GET /admin/etl/overview`：ODS / DWD / DIM / DWS / ADS 分层行数 + 各表最新业务时间 + 最近 10 次运行 + 调度状态。
  - `POST /admin/etl/run`：手动触发一次完整 ETL；已有任务在跑时返回 409，成功返回 `elapsed_seconds / ods_rows / dwd_rows / metadata_fields`。
- `src/api.py`：FastAPI，lifespan 启动调度器；`/health` 暴露调度状态；治理端点齐全。
- 前端 `frontend/`：React + Vite 单页，五个页面各自独立成组件（单页内导航：数据总览 / 数据接入 / 任务管理 / Agent 分析 / 治理台）：

  | 文件 | 职责 |
  |---|---|
  | `src/App.jsx` | 仅壳层：侧边导航 + 顶栏 + 页面槽位（约 100 行） |
  | `src/pages/OverviewPage.jsx` | 总览：任务 / Token 趋势、Agent 成本排行 |
  | `src/pages/TasksPage.jsx` | 任务列表、筛选分页、详情弹窗、审批 / 恢复 / 重试 |
  | `src/pages/AgentsPage.jsx` | 对话式问数 + 右侧执行详情 |
  | `src/pages/DataIngestionPage.jsx` | 数据接入：ETL 概览请求、手动触发、执行后刷新 |
  | `src/pages/EtlPanel.jsx` | 数据接入的展示层：分层行数卡、分层明细、最近运行 |
  | `src/pages/GovernancePage.jsx` | 治理台：元数据 / 知识库 / 审计三个页签 |
  | `src/constants.js` | 导航项、页面标题、工作流步骤 |

  页面常驻挂载、用 `display` 控制显隐，切页不丢对话与筛选；需要数据的页面通过 `active` 属性自行决定是否请求。

- 一键启动：`start.bat`（Windows 双击）/ `./start.sh`（Git Bash）/ `python start.py`。
  自动选 venv 解释器、等 `/health` 就绪再起 vite、依赖缺失时自动 `npm install`、就绪后开浏览器，Ctrl+C 一并停止。

---

## 3. Git 状态（重要）

| 提交 | 内容 | 推送状态 |
|---|---|---|
| `47f82ae` | 企业治理全套 | ✅ 已推 |
| `39957ce` | 元数据 ETL 末尾自动同步 + 过期字段清理 | ✅ 已推 |
| `e96a135` | chat/clarification/analysis_planner 包装成 Agent | ✅ 已推 |
| `a2a5136` | 混合 RAG（BM25 + Chroma + 语义向量） | ✅ 已推 |
| `a8e083c` | Agent 体系完善（上下文/RAG 接入/tool calling） | ✅ 已推 |
| `b3bd327` | 本文：STATUS.md 交接更新 | ✅ 已推 |

**本地与远端已同步**（远端 HEAD `b3bd327`）。若后续再遇代理 502 / 连接重置，用无代理方式推送：

```bash
env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy git -C "D:/AI_Projects/DA_Multi_Agent_Workflow_rebuild" push origin main
```

`.gitignore` 已排除 `.env`、`.workbuddy/`、`data/chroma_db/`、`data/fastembed_cache/`、`node_modules/`、`.venv/` 等。

---

## 4. 关键决策记录

| 决策 | 结论 | 原因 |
|---|---|---|
| 分析内核 | Python FastAPI + 手写状态机，**不迁 LangGraph** | 迁移会破坏断点续跑/人工审批/租约心跳三大机制，且这些是简历核心资产 |
| Tool calling | 方案 B：只引 LangChain 工具层，状态机不动 | 渐进引入，审批门禁不受影响 |
| Tool calling 主链路 | **2026-11-29 收敛：只保留工具方案，删除双模分支** | 双模是过渡态；统一后 Agent 能力表述干净，且模型自行决定是否调工具，不调则成本≈原生 |
| 调度 | APScheduler（非 n8n） | 已落地并验证 |
| 向量库 | Chroma（嵌入式持久化） | 无需独立服务 |
| 字段/表名 | 英文表名 + 中文字段名 | 用户已认可 |
| 反引号 | prompt 强约束方案 A | 已落地 |
| QA 返工 | 最多 2 次 | 用户定 |
| DIM 复合键 | 平台 + ID | 用户定 |

---

## 5. 验证结果

### 2026-11-27（Agent 体系完善）
- `python main.py`：ODS 1000 / DWD 1000 / 元数据 87 字段 / 清理 0 条 / 0.92s。
- `python demo_a2.py`：端到端 `completed`，QA 通过，报告含表格 + GMV 占比 + 运营建议；15903 Token / 0.056 元。
- 6 个步骤（含新增 `knowledge_retrieval`）全部 `completed` 落库，RAG 命中 3 条，审计有留痕。
- 断点续跑、QA 返工循环、权限拦截、敏感词拦截、CSV 导出、RAG 三模式检索均验证通过。

### 2026-11-29（tool calling 收敛后回归）
- `python demo_a2.py`：端到端 `completed`，QA 通过，6 步骤全 `completed`；**16365 Token / ¥0.0628**（tool_agent 5146 Token / ¥0.0279）。
- **模型首轮直接输出 SQL，零工具调用**——印证「prompt 已注入全表 Schema 时，工具只在信息装不下时才被触发」，此时成本≈原生 + 工具 schema 固定开销。
- 返回的 SQL 为纯文本（无代码块、无解释），`extract_sql()` 本次未触发但已就绪。
- `extract_sql()` 单测 5 种形态全通过：纯 SQL / ```sql 代码块 / 无语言标记代码块 / 前置说明文字 / 空串。
- 轮次耗尽兜底单测通过：`max_rounds=1` 强制触发，返回 `SELECT COUNT(*) AS row_count FROM dws_kol_daily`，**不再返回「轮次已达上限」提示语**。

### 2026-11-29 清空 prompt 预置信息后回归
- `python demo_a2.py`：端到端 `completed`，QA 通过，执行步骤由 7 个降为 6 个（`knowledge_retrieval` 移除）。
- **模型自主调用工具 4 次 / 3 轮**：`list_allowed_tables` → `get_table_schema` + `search_business_docs`（同轮并行）→ `get_table_schema`（补查第二张表）→ 输出 SQL。
- 产出 SQL 使用窗口函数（`SUM(...) OVER (PARTITION BY ...)`）计算占比与累计占比，比预置 schema 时的子查询版本更简洁；返回 12 行，QA 通过。
- 成本对比：**16365 Token / ¥0.0628（预置信息、零工具调用）→ 17740 Token / ¥0.0506（无预置、4 次工具调用）**。Token 增 8.4%，但成本降 19.5%——input 单价远低于 output，且模型不再需要长推理。
- 结论：**「把信息塞进 prompt」不等于省钱，反而抑制了工具价值**。真正的成本大头在模型推理输出，不在工具检索。

### 2026-11-29 新增字段自适应演示（最有说服力的一幕）
全程**不改一行代码**，只做 DDL + 元数据同步：
1. `ALTER TABLE dwd_orders ADD COLUMN 营销渠道 VARCHAR(16)`，用 `ELT(CRC32(订单ID) % 4 + 1, '直播','短视频','搜索','商城')` 回填 1000 行。
2. **对照组**：此时 `get_schema_context(['dwd_orders'])` 不含 `营销渠道`——元数据字典未同步，模型看不到。
3. `sync_metadata()` 后字段数 87→88，字典自动采集到 `营销渠道：成交来源渠道：直播/短视频/搜索/商城`。
4. 问「各营销渠道的 GMV 和退款率表现，哪个值得加大投放」：模型调 `list_allowed_tables` → `get_table_schema` + `search_business_docs`，产出按 `营销渠道` 分组的 SQL，4 行结果与回填数据完全一致（商城 29451 / 搜索 25075 / 直播 22212 / 短视频 19069），报告给出「商城高 GMV 高退款、搜索最低退款率」的渠道结论。10847 Token / ¥0.0315。
5. 连带修复审计缺陷：`result[:500]` 把 530 字 schema 的最后 30 字（恰好是新加的列）截掉了，改为存 `result_chars` + `result_head(400)` + `result_tail(200)`，现在审计可完整回溯模型看到了哪些字段。

### 2026-11-30 Word 文档上传 + 表结构补类型

- 新增 `POST /admin/rag/documents/upload`：`.docx` / `.txt` / `.md` 上传，解析后走原有切块与向量化链路。实测上传《GMV 统计口径说明.docx》（含 3 行指标表）→ `chunk_count=1`、`embedding_model=bge-small-zh-v1.5`，hybrid 检索能命中，表格按 `指标 | 计算公式 | 是否含退款` 保留。
- 用该文档跑问数「按平台统计 GMV 和净GMV」：模型检索到 Word 口径后写出 `SUM(订单总额) - SUM(COALESCE(退款金额,0))`，结果抖店 95807/87456、微信 82272/74159、小红书 78912/74503，QA 通过。
- **顺手修一个真 bug**：首跑该问题时报 `1525 Incorrect DATETIME value: ''`——模型看不到字段类型，对 `支付时间` 写了 `<> ''`。根因是 `get_schema_context` 只输出「字段名：注释」，把字典里的 `column_type` 丢掉了。改为输出 `- 支付时间 (datetime)：订单支付时间`，并在 prompt 约束里明确「空串只能与字符串比较，datetime/decimal 判空用 IS NULL」。复跑通过。

### 2026-11-30 增量采集水位线

- 新增 `sys_sync_state` + `src/etl/watermark.py`（get / save / 列表），`api_client` 改成决策层：`fetch_incremental()` 返回 `FetchResult`（订单 + 窗口 + 水位线 + 本次最大业务时间），`fetch_data()` 保留为兼容壳。
- 三段实测：全量 1000 条 → 增量 46 条（ODS/DWD 稳定 1000 行）→ 回拨到 11-20 后拉 289 条、水位线自动回到 11-26。
- 关键取舍：**推进放在 `main.run_etl` 末尾而不是采集后**。采集成功但 DWD 失败时，水位线不动，下次重跑同一窗口，靠 upsert 幂等兜住，不会漏数。
- 前端「数据接入」页补了水位线卡片和「采集」列，overview 与审计 detail 都带上 `collect_mode / window / fetched_rows`。

### 2026-11-30 多轮对话完善

跑了三轮真实对话（同一 conversation）：

| 轮次 | 用户原话 | resolved_question |
|---|---|---|
| 1 | 按平台统计 GMV 和净GMV | 按平台统计GMV和净GMV |
| 2 | 那退款率呢 | 按平台统计退款率（退款金额/订单总额），并给出各平台的退款率数值 |
| 3 | 只看抖店 | 按平台统计 GMV、退款金额和退款率，仅筛选平台为抖店的数据 |

第 3 轮同时继承了第 1 轮的 GMV 和第 2 轮的退款率，说明「多轮累积」是通的。

- 对话落库验证：第 1 轮 2 条（user + 等待审批），审批后 3 条（+ 执行结果 JSON）。原来只有 completed 才写。
- 上下文压缩：会话 f3989f40 实测 2412 字 / 2153 token → 1012 字 / 857 token。
- 修掉一个连锁 bug：第 3 轮首跑时 `supervisor.py:82` 报 `'list' object has no attribute 'get'`，模型把 JSON 包成了数组。这是对话变长后的格式漂移，加解析兼容 + 纠错重试后通过。

### 2026-11-30 三层评测体系（收尾）

目标：把「系统好不好」从口头判断变成可复现的数字，用于项目总结与简历。

**一、补齐另外两层**

| 层级 | 文件 | 规模 | 结果 |
|---|---|---|---|
| 路由改写 | `routing_cases/ routing_eval` | 16 条 × 3 次 | 类型/要素/断言/首轮合规/稳定率全 100% |
| RAG 检索 | `rag_cases.py / rag_eval.py`（新） | 12 篇语料，20 有答案 + 10 无答案 | 混合检索 Recall@3 **100%**、MRR 0.908，比 BM25 提升 **11.1%** |
| 端到端 | `agent_cases.py / agent_eval.py`（新） | 13 条覆盖 5 类任务，跑 2 轮 | 通过率 **100%**（两轮一致）、QA 一次通过 100%、单任务 ¥0.024 / P50 9.4s |

RAG 评测的关键设计：自建 12 篇业务语料（口径/字段/权限/门禁/SLA/大促/申诉/时区），彼此有干扰；20 条 query 用真实口语而非文档标题；**10 条无答案 query 单独测「敢不敢说没查到」**。由此得到两条结论：
- 混合检索把 Recall@3 从 90% 拉到 100%，补的是 BM25 漏掉的语义改写；
- **排序能力 ≠ 拒答能力**：RRF 分数永远在 0.032 附近，不携带绝对相关性，不能当阈值；线上应「混合检索取结果 + 向量余弦分判拒答」（向量阈值 0.575，拦截 70% 无答案、误拒 0%）。

端到端评测模拟「总是同意的审批人」，同时把审批触发率记成指标——13 条中 9 条 SQL 任务全部触发人工审批，说明门禁在生效，但也说明日常使用每条都要人点一下，是体验待优化项。

**二、评测暴露并修掉的缺陷**

1. **CTE 被安全白名单误杀**：`extract_sql` 从第一个 SELECT 截断，把 `WITH ... AS (` 砍掉；白名单又把 CTE 别名当物理表。修法：保留 WITH 起点、白名单跳过 CTE 别名、允许 WITH 开头的只读语句（写操作仍被 forbidden 正则拦截）。回归验证：`WITH x AS (...) DELETE` 仍被拦。
2. **断言绑死实现**：TopN 用例要求 `LIMIT 5`，模型用 `RANK() OVER ... WHERE 排名 <= 5` 被判失败——SQL 完全正确。改为「任一正确写法命中」，断言不该替模型选实现。
3. **模型无谓引入敏感字段**：算「客单价/人头」时自行加 `COUNT(DISTINCT 用户ID)`，触发 L3 拦截、任务失败。拦截是对的（已固化为 E13 用例），但生成端应约束「非必要不查敏感字段」。

**三、指标口径清理**

端到端评测会真实创建任务，若不排除会让质量页的运营指标失真（失败被拦、成本被摊薄）。新增 `data/eval/agent_task_ids.json` 留档评测任务 ID，`metrics_service` 在任务统计与成本查询里统一排除。清理后运营口径：81 个业务任务、成功率 81.0%、QA 一次通过 76.0%、单任务 ¥0.0127。

**四、前端与产物**

- `/metrics/quality` 增加 `rag_evaluation` / `agent_evaluation`；质量页加两张卡片（三策略对比表、端到端用例表）。
- 评测报告：`EVAL_REPORT.md`（三层结果 + 4 个缺陷 + 5 条局限 + 简历表述）。
- 三个命令可复现：`routing_eval --repeat 3`、`rag_eval`、`agent_eval`。

### 2026-11-30 会话持久化

库里已有 52 个会话、128 条消息，但前端只存内存变量，刷新即丢。补齐两端：

- 新增 `GET /conversations`（`limit/offset`）：按最后活跃时间倒序，返回标题（首条用户提问截 30 字）、消息数、最后任务状态；任务状态用一次 `IN` 查询批量补齐，避免逐行回表。
- 新增 `GET /conversations/{id}`：完整消息 + 该会话涉及任务的状态映射（含 `resolved_question`，用 `JSON_EXTRACT` 从 `state_json` 取），用于还原「待审批」态。
- 前端 Agent 页改为三栏：会话列表（236px）| 对话 | 任务详情。点会话还原消息、自动定位到最后一条任务并加载详情，待审批的会话可直接在右侧继续批准/拒绝。
- 审批后不再只改本地气泡，而是回库重取整段会话，保证「界面上看到的 = 库里存的」。
- 会话列表仅在首次进入该页时拉取（`active` 门控），不拖慢首页。
### 2026-11-30 质量指标与改写评测

新增「质量与成本」页（`/metrics/quality` + `QualityPage.jsx`），把散在四张表里的证据拼成六个 KPI：

| 指标 | 当前值 | 口径 |
|---|---|---|
| QA 一次通过率 | 76.2% | `qa_attempts ≤ 1` 且完成的 / 触发过质检的任务（21 个样本） |
| 返工率 | 14.3% | `qa_attempts ≥ 2` 的任务 |
| 审批拦截率 | 11.3% | 被拒 7 / (放行 55 + 被拒 7) |
| 单任务成本 | ¥0.0124 | 总成本 ¥0.9554 / 77 个任务；已排除评测用量 |
| P95 时延 | 83.1s | P50 11.0s，58 个样本，>600s 的人工挂起不计入 |
| 改写通过率 | 100% | 16 条人工标注评测集（断言已加严，见下节） |

多轮改写评测（`src/evaluation/`）：`python -m src.evaluation.routing_eval` 跑 16 条用例，覆盖单轮、指标/维度/平台/时间省略追问、排序 TopN、口径问答、能力边界、歧义澄清、无关领域、敏感导出、环比、跨轮合并、否定修正、阈值筛选。

- 结果：类型准确率 100%、要素召回率 100%、正则命中率 100%、单例 ¥0.0035 / 1.19s，全量 ¥0.0561（`run_id=20261130184322`）。
- 历史：加严断言前为 93.8%，唯一失败 R15「不是抖店，是小红书」走了 clarification。后续重复测试发现 R15 本身**不稳定**（3 次里 2 次 sql、1 次 clarification），说明单次跑批的分数不可当趋势用。
- 观察：R09 首轮会返回纯文本而非 JSON，靠 supervisor 的纠错重试兜住——长上下文下格式漂移确实存在，但被兜底机制吸收了。
- 评测用量以 `eval-` 前缀打标，`metrics_service` 里显式排除，避免稀释「单任务成本」。

### 2026-11-30 评测断言加严（修弱断言）

原断言只有「要素组子串匹配」，能判断词在不在，判断不了逻辑方向。典型漏洞：R16 只要出现「退款率」和「10」就算通过，模型写成「退款率**低于** 10%」照样满分。

新增两类正则断言（`routing_cases.py`）：

| 字段 | 语义 | 用例 |
|---|---|---|
| `expect_patterns` | 独立约束，每条都必须命中 | R06 数字边界 `(?<!\d)10(?!\d)`、R13 必须保留「最高」、R16 必须含「超过/大于/高于」 |
| `forbid_patterns` | 命中任意一条即判失败 | R06 禁「升序/从低到高」、R09 禁 `select`、R16 禁「低于/小于/不足」 |

同时修掉三个基础设施缺陷：

1. **要素匹配对空格敏感**：「净 GMV」匹配不到子串「净gmv」，被判成没理解。改为匹配前统一压掉空白（`compact()`），正则仍用原文以保留 `\s*` 控制。这是假失败的典型来源。
2. **评测用量跨轮累加**：`task_id` 固定为 `eval-R01`，`llm_usage_logs` 每次跑批都往里加，单例成本被摊厚 4 倍（¥0.0142 虚假 vs ¥0.0035 真实）。改为 `eval-{run_id}-{cid}`，每轮独立。
3. **模型返回的 JSON 里有未转义引号**：`"reason": "用户说"那它呢"，指代不明"` 让 `json.loads` 失败，重试两次后抛异常使任务 failed。`supervisor.py` 新增 `_escape_inner_quotes()`：字符串内的 `"` 若后面不跟 `,` `}` `]` 或结尾，就视为内容引号并转义；另配套去代码块包裹、去尾随逗号。

验证方式：断言器先用 15 条构造输出离线自测（方向反、数量错、越界 SQL、正常输出），全部符合预期后才跑真实评测，避免拿未验证的尺子量模型。

### 2026-11-30 补 R09 澄清示例 + 路由温度固定

目标：把首轮合规率从 91.7% 拉回 100%，根因是「该澄清时模型输出人类可读文本」。

**一、prompt 改动（`src/prompts/supervisor.py`）**

- 第五节输出要求第 1 条改为：**任何** task_type（含 clarification、reject）都只输出 JSON 对象，不得自然语言回答/反问/拒绝。
- 新增第六节「输出示例（只示范输出形态）」：一条 clarification 正确 JSON + 一条错误自然语言对照，并注明「不改变判断标准，不能因为句子短就选 clarification」。

**二、第一版改错了，记录了副作用**

初版把 5 类任务各给一个示例、clarification 排第一，并加了一段「最容易出错的地方」强调。结果 48 次调用里类型准确率掉到 **85.4%**，clarification 泛滥：R02「那净GMV呢」、R03「按达人拆一下」、R06、R15、R16 都被误判成澄清。精简为一个形态示例后仍是 **87.5%**。

结论：给 few-shot 示例等于给类别加权，clarification 被抬成「不确定时的默认出口」。示例只该固定格式，不该重复解释语义。

**三、真正的根因是采样温度，不是 prompt**

`route_task` 调 `chat_with_deepseek` 时没传 temperature，走 DeepSeek 默认值。同一 prompt、同一上下文，直接对比实验（每条 6 次）：

| 用例 | temp=0 | temp=1 |
|---|---|---|
| R03 按达人拆一下 | sql×6 | sql×6 |
| R04 只看抖店 | sql×6 | sql×5 + clarification×1 |
| R05 改成上个月 | sql×6 | sql×6 |
| R15 不是抖店，是小红书 | sql×3 + clarification×3 | sql×3 + clarification×3 |

修复：`chat_with_deepseek` 新增可选 `temperature`（None 表示不下发，其它 Agent 行为不变），supervisor 调用固定传 `0`。

**四、结果（独立跑两轮，各 48 次调用）**

| 指标 | 改前 | 改后（两轮一致） |
|---|---|---|
| 类型准确率 | 100%（含运气） | **100%** |
| 要素召回率 | 100% | 100% |
| 断言命中率 | 100% | 100% |
| 首轮合规率 | 91.7% | **100%** |
| 格式重试率 | 8.3% | **0%** |
| 稳定率 | 100% | 100% |
| R09「那它呢」 | 3/3 需重试 | 3/3 首轮合格 |
| 单次调用成本 | ¥0.0038 | ¥0.0039（重试消失，成本持平） |

留档：`data/eval/history/20261130190130.json`、`20261130190241.json`。

**五、由此得到的方法论**

稳定性问题要分开归因：prompt 决定「话怎么说」，温度决定「同一条话是否每次一样」。分类任务（路由）没有创造性诉求，温度就该是 0；生成任务（报告措辞）保留默认温度。之前的「100% 通过率」是温度随机下的偶然值，不能作为基线。

**遗留**：R15「不是抖店，是小红书」在对照实验里两种温度都抖，说明它本身踩在语义边界（否定修正后是否保留历史指标没有明确说法）。评测两次都过，但那是样本少，不能算已解决。


### 2026-11-30 评测稳定性与趋势留档

断言改严只解决「判得对不对」，不解决「同一条跑两次结果一样吗」。本轮补两件事。

**一、`--repeat N`：把不确定性变成数字**

```bash
python -m src.evaluation.routing_eval --repeat 3
```

每条用例独立调用 N 次，新增三个指标（`summarize` 里固定按「调用次数」算分母，repeat 变化时仍可比）：

| 指标 | 定义 | 本次（16 条 × 3 次 = 48 调用） |
|---|---|---|
| 通过率 | 通过调用 / 总调用 | 100% |
| 首轮合规率 | 一次就通过、没用格式重试 / 总调用 | **91.7%** |
| 格式重试率 | 需要纠错重试的调用 / 总调用 | 8.3% |
| 稳定率 | N 次结论完全一致的用例 / 用例数 | 100% |

关键发现：**通过率 100% 是假象**。48 次调用里有 4 次靠格式纠错重试兜住，首轮合规率只有 91.7%。其中 R09「那它呢」三次**全部**需要重试（`attempts=[2,2,2]`），成本翻倍到 ¥0.0218——这是系统性缺陷而非随机抖动：模型判断「该向用户澄清」时会顺手输出人类可读的文本，而不是 JSON。

为支持这个口径，`route_task` 返回值新增 `llm_attempts`（1=首轮合规，2=重试后成功）；`workflow.py` 只读 `task_type/reason/resolved_question`，多这个键不污染状态。

**二、按 run_id 留档趋势**

- 每轮结果写 `data/eval/history/{run_id}.json`，`latest` 之外保留全量快照。
- `load_history(limit=30)` 只取 summary 关键字段（完整 cases 太占空间）。
- `GET /metrics/quality` 的 `evaluation` 里多了 `history` 数组，前端用 recharts 画「通过率 vs 首轮合规率」双线图；历史点少于 2 个时不渲染，避免孤点。

**三、顺手修一个口径陷阱**

`avg_cost_per_case` 在 repeat=3 时是三条合计，和 repeat=1 不可比。新增 `avg_cost_per_call`（总成本 / 总调用），本轮 ¥0.0038；旧结果缺该字段时由 `_backfill_summary()` 反算补齐，避免前端显示 `--`。

**四、R15 的抖动这轮没复现**

上一轮手工重复 3 次得 `sql/clarification/sql`，本轮 48 次调用里 R15 三次全是 `sql`。说明这个抖动概率低于 1/3，或与特定上下文相关。这也是为什么「稳定率 100%」不能写成「链路完全确定」——样本不够，只能说本轮没抓到。


### 2026-11-30 历史任务筛选改稳

旧版是「中文切两字窗口 + 那/呢/它正则兜底」，实测三个硬伤：

| 问题 | 现象 |
|---|---|
| 两字窗口噪声 | 「GMV 和净GMV 的区别」匹配到「刚才的问题是什么」，命中的是「是什」 |
| 同题重复占位 | 同一问题重试产生 5 条摘要，一次占满 5 个名额 |
| 零关键词追问 | 「只看抖店」匹不到任何任务，只能靠正则表，表外一律丢失 |

新版（`select_context_tasks`）三条规则叠加：

1. **最近 3 条无条件带上**。历史摘要每条才几十字，多带三条的成本远低于丢上下文的代价；正则表整个删掉。
2. **jieba 分词 + IDF 加权**。高频词（平台、统计）权重自动趋近 1，低频词（抖店、退款率）权重更高；停用词表只留虚词与提问脚手架，业务词一个都不丢。
3. **同题折叠 + 同题重试置顶**。同一问题只留最新一条；问题原样重发（拒绝/失败后重试）时强制入选并标 `retry`。

其他：返回按时间正序，便于模型顺着叙事理解；每条带 `selection_reason`（retry/recent/keyword），日志输出 `{retry:1, recent:3}` 分布；`limit_context_size` 裁剪历史时改为保留最新的若干条（原来从头截，恰好丢掉追问最需要的近期任务）。14 个单测全绿，另修了 `test_retry_task` 里一处直接打真实 MySQL 的用例（补两个 mock）。

---

## 6. 下一步候选（按优先级）

1. **补推本地提交**（若遇网络问题，见第 3 节无代理推送命令）。
2. **RAG 效果演示**：Word 口径文档已可上传并验证生效，下一步可换成"GMV 不含退款"的反向口径做对比演示（同一问题，两种口径两种 SQL）。
3. **文档管理补齐**：目前只有上传与列出，没有删除/更新接口。知识库里已有 3 篇口径测试文档，重复口径会一起被检索到，建议后续加 `DELETE /admin/rag/documents/{doc_id}` 并级联清理 Chroma。
4. **采集层剩余两项**（水位线已完成）：① 限流与配额退避（`COLLECT_QPS` + 429 单独重试策略）；② 批次对账（拉取条数 vs ODS 新增条数 vs DWD 通过条数，差异超阈值告警）。平台拆维度采集（每平台一条水位线）也在此步一起做。
5. **评测可信度（三层已建成）**：① 路由改写、RAG 检索、端到端任务三层均可一条命令复现，结论见 `EVAL_REPORT.md`。② 剩余：R15「不是抖店，是小红书」在温度对照实验里仍会摆到 clarification，本质是用例没界定「否定修正后是否沿用历史指标」。③ 报告质量目前只有「要素存在性 + LLM 自评」，缺真人评分样本，要更强结论需 20-30 条人工打分做校准。
6. **质量口径剩余两项**：① QA 样本仅 21 个（早期任务没有 `qa_attempts`），要更有说服力需补跑一批带质检的任务；② 时延受人工审批等待影响，后续可拆「模型耗时」与「人工等待」两段。
7. **会话管理增强**（可选）：目前只能新建与切换，缺重命名与删除；52 个会话里有大量重复测试会话，后续可加 `PATCH /conversations/{id}`（标题）与 `DELETE /conversations/{id}`（级联删消息）。
8. **清理演示字段**：`dwd_orders.营销渠道` 是为演示加的实验字段，若要恢复原状执行 `ALTER TABLE dwd_orders DROP COLUMN 营销渠道` 并重跑 `sync_metadata()`。**建议保留**——它是「DDL 变更无需改代码」这一卖点的现场证据。
9. **简历提炼**（用户主动提再做）：AI 产品经理代表作，突出全链路、人工审批门禁、多 Agent 编排、治理闭环、成本管控。

---

## 7. 已知遗留项

- `.env` 有明文 API key，建议用户去 DeepSeek 控制台轮换（我无法代劳）。
- ~~前端 `App.jsx` 1865 行未拆组件。~~ 已完成：拆为 `pages/` 下四个组件 + `constants.js`，App.jsx 只剩壳层。
- 元数据同步只覆盖 6 张受管表，非实时（ETL 末尾触发，有分钟级滞后）。
- 数据源是 mock 订单 + 抖店采集器骨架，未接真实电商平台凭证。
- 飞书交互端未移植（当前只有 Web）。
