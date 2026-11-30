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

---

## 6. 下一步候选（按优先级）

1. **补推本地提交**（若遇网络问题，见第 3 节无代理推送命令）。
2. **RAG 效果演示**：Word 口径文档已可上传并验证生效，下一步可换成"GMV 不含退款"的反向口径做对比演示（同一问题，两种口径两种 SQL）。
3. **文档管理补齐**：目前只有上传与列出，没有删除/更新接口。知识库里已有 3 篇口径测试文档，重复口径会一起被检索到，建议后续加 `DELETE /admin/rag/documents/{doc_id}` 并级联清理 Chroma。
3. **清理演示字段**：`dwd_orders.营销渠道` 是为演示加的实验字段，若要恢复原状执行 `ALTER TABLE dwd_orders DROP COLUMN 营销渠道` 并重跑 `sync_metadata()`。**建议保留**——它是「DDL 变更无需改代码」这一卖点的现场证据。
4. **简历提炼**（用户主动提再做）：AI 产品经理代表作，突出全链路、人工审批门禁、多 Agent 编排、治理闭环、成本管控。

---

## 7. 已知遗留项

- `.env` 有明文 API key，建议用户去 DeepSeek 控制台轮换（我无法代劳）。
- ~~前端 `App.jsx` 1865 行未拆组件。~~ 已完成：拆为 `pages/` 下四个组件 + `constants.js`，App.jsx 只剩壳层。
- 元数据同步只覆盖 6 张受管表，非实时（ETL 末尾触发，有分钟级滞后）。
- 数据源是 mock 订单 + 抖店采集器骨架，未接真实电商平台凭证。
- 飞书交互端未移植（当前只有 Web）。
