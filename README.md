# DA Multi-Agent Analytics · 电商数据智能分析平台

> 用一句中文问题，换回一份**带 SQL、带数据、经过质量检查**的分析结论。
> 全过程有人工审批门禁、字段级权限拦截和完整审计留痕。

---

## 1. 产品定位

**它不是一个聊天机器人，而是一条「数据请求 → 可交付结论」的生产线。**

| 维度 | 说明 |
|---|---|
| 目标用户 | 电商运营、类目负责人、数据分析师（不需要会写 SQL） |
| 核心场景 | 日常问数（各平台 GMV / 退款率）、异常诊断（达人为什么掉量）、口径问答（净 GMV 怎么算） |
| 交付物 | 查询 SQL + 结果集 + 文字结论（含指标解读与建议），可导出 CSV |
| 与 BI 的差别 | BI 给你图表让你自己看；这里给的是「结论 + 依据 + 可复核的 SQL」，并且每次执行都可审计 |
| 明确不做 | 拖拽式自助 BI、实时大屏、写操作（全链路只读） |

### 它解决的具体痛点

1. **问数排队**：运营提一个取数需求，分析师半天才回；口语化问题还要来回确认口径。
2. **口径不一致**：同叫「GMV」，有人算含退款、有人算不含，报表对不上。
3. **AI 直接查库不可信**：模型生成的 SQL 没人复核就执行，风险不可控；出了错也查不到是谁、看了什么字段。
4. **长会话跑偏**：「那它呢」「只看抖店」这类追问，模型经常接不住上一轮的指标和维度。

对应的四层设计：**路由改写 → 检索口径 → 生成执行 → 质检交付**，每一层都有可独立评测的输入输出。

---

## 2. 一次提问发生了什么

```
用户：只看抖店，最近 7 天每天的支付订单数
  │
  ├─ ① 入口治理      敏感词 / 越权请求在创建任务前就被拦下
  ├─ ② 上下文装配    最近 20 条对话（AI 回复压成 200 字）+ 关键词筛出的 5 条历史任务
  ├─ ③ Supervisor    判定任务类型（sql / analysis / chat / clarification / reject）
  │                  并把「只看抖店」这类追问改写成完整问题
  │                  → 「查询最近 7 天抖店每天的支付订单数」
  ├─ ④ 工具调用      模型按需拉取：表清单 / 表结构 / 业务口径文档（不预置进 prompt）
  ├─ ⑤ SQL 生成      只读 + 表白名单校验 → 权限治理（敏感字段、回溯天数）
  ├─ ⑥ 人工审批      ⏸ 等待确认（可拒绝、可断点恢复）
  ├─ ⑦ 执行查询      数仓查询 + 空结果友好提示
  ├─ ⑧ 分析 / 报告   按需进入分析规划 → 报告生成
  ├─ ⑨ QA 质检       不通过则携带意见返工（最多 2 次）
  └─ ⑩ 交付          对话回复 + 报告 + CSV 导出 + 全链路 trace_id 审计
```

八步里任何一步失败都会写回对话，用户可以看到「卡在哪」，而不是只得到一句「失败了」。

---

## 3. 核心能力

| 能力 | 实现要点 |
|---|---|
| 自然语言问数 | Text2SQL，只读 + 表白名单 + 反引号约束；表结构由模型运行时通过工具获取 |
| 多轮对话 | 只在 Supervisor 一处做「问题改写」，下游步骤只看改写后的完整问题；实测三轮追问能同时继承 GMV 与退款率 |
| 人工审批门禁 | SQL 执行前暂停，支持批准 / 拒绝 / 恢复；任务带租约心跳，进程挂掉后不会永久占死 |
| 质量闭环 | QA Agent 自检覆盖率与结论一致性，不通过携带意见返工，最多 2 次 |
| 数仓分层 | ODS → DWD → DIM → DWS → ADS，英文表名 + 中文字段名，写入幂等（upsert） |
| 增量采集 | 水位线表驱动窗口，回看 1 天补偿 T+1 变更；**全流程成功后才推进水位线** |
| 业务口径知识库 | BM25 + Chroma 向量 + RRF 混合检索；支持 `.docx` / `.txt` / `.md` 上传，模型在生成 SQL 时按需检索 |
| 治理与审计 | 元数据字典自动同步、字段级权限、入口拦截、全链路 trace_id、CSV 导出带 BOM |
| 运维台 | React 单页：总览 / 数据接入 / 任务管理 / Agent 分析 / 质量 / 治理六个视图 |
| 评测体系 | 三层评测（路由 / 检索 / 端到端），一条命令复现，按 run_id 留档趋势 |

**数据规模（本地 mock 数据集，实测）**：ODS 1000 · DWD 1000 · DIM 商品 24 / 达人 36 · DWS 612 · ADS 69。

---

## 4. 界面预览

以下截图来自本地运行的完整链路（`python start.py` 后直接打开前端）。

![数据总览](docs/screenshots/01-overview.png)

**数据总览**：任务量、成功率、Token 消耗趋势与 Agent 成本排行，一眼看出钱花在哪个角色上。

![Agent 分析](docs/screenshots/05-agent-analysis.png)

**Agent 分析**：左侧历史会话、中间结论与 SQL、右侧执行步骤与查询结果；审批前会明确提示「已生成 SQL，等待你审批后执行」。

![质量与成本](docs/screenshots/06-quality-and-cost.png)

**质量与成本**：QA 一次通过率、返工率、审批拦截率、单任务成本、P95 时延，以及「改写通过率 / 首轮合规率 / 评测稳定率」三个评测指标。

其余视图：

| 视图 | 截图 | 说明 |
|---|---|---|
| 数据接入 | [02-data-ingestion.png](docs/screenshots/02-data-ingestion.png) | 分层行数卡、增量水位线、最近运行记录 |
| 任务列表 | [03-tasks.png](docs/screenshots/03-tasks.png) | 状态/类型筛选、按问题检索、分页 |
| 任务详情 | [04-task-detail.png](docs/screenshots/04-task-detail.png) | 步骤进度、Token 与成本明细、SQL 与结果 |
| 治理台 · 元数据字典 | [07-governance-metadata.png](docs/screenshots/07-governance-metadata.png) | 6 表 88 字段，字段类型与含义可查 |
| 治理台 · 知识库 | [08-governance-knowledge.png](docs/screenshots/08-governance-knowledge.png) | 文档上传（Word/文本）、切块、检索测试 |
| 治理台 · 审计日志 | [09-governance-audit.png](docs/screenshots/09-governance-audit.png) | 按 trace_id / task_id 回溯全链路事件 |

---

## 5. 技术架构

```
┌──────────────────────────────────────────────────────────────┐
│  React + Vite 运维台（六页，页面常驻挂载，切页不丢状态）        │
└───────────────────────────┬──────────────────────────────────┘
                            │ HTTP
┌───────────────────────────▼──────────────────────────────────┐
│  FastAPI（src/api.py）                                        │
│  /chat  /tasks  /conversations  /metrics/quality  /admin/*    │
├──────────────────────────────────────────────────────────────┤
│  工作流内核 src/core/workflow.py（手写状态机，非 LangGraph）    │
│  断点续跑 · 租约心跳 · 审批门禁 · 预算拦截 · 审计              │
├────────────┬────────────┬────────────┬───────────────────────┤
│ 8 个 Agent │ 工具层      │ 治理层      │ 服务层                │
│ 路由/规划  │ 查表结构    │ 元数据字典  │ 任务服务 / 调度        │
│ SQL/报告   │ 查字段字典  │ 权限 / 入口 │ 指标聚合 / 会话        │
│ QA/知识    │ RAG 检索    │ RAG / 审计  │ 评测（三层）           │
│ 闲聊/澄清  │（只读三类） │ 导出        │                       │
├────────────┴────────────┴────────────┴───────────────────────┤
│  MySQL：14 张表（数仓 6 + 治理 4 + 水位线 1 + 业务 3）          │
│  向量：Chroma（嵌入式）+ bge-small-zh-v1.5（fastembed，可离线） │
│  模型：DeepSeek（OpenAI 兼容端点，tool calling 已验证）        │
└──────────────────────────────────────────────────────────────┘
```

**Agent 编制（8 个角色）**：Supervisor（路由 + 改写）、Analysis Planner（分析规划）、Knowledge（口径检索，作为工具后端）、SQL（Text2SQL）、Report（报告生成）、QA（质检返工）、Chat（闲聊问答）、Clarification（澄清话术）。

---

## 6. 关键设计取舍

| 决策 | 选择 | 理由 |
|---|---|---|
| 编排内核 | **手写状态机，不迁 LangGraph** | 断点续跑、审批门禁、租约心跳依赖对每一步的完全控制；迁移会破坏这三个机制 |
| 工具暴露范围 | 只暴露 3 个**只读**工具 | 执行类能力不交给模型，审批门禁才不会被绕过 |
| Schema 注入 | **不预置进 prompt**，改为运行时查询 | 新增字段（如 `营销渠道`）只需 DDL + 元数据同步，**零代码改动**即可被问到 |
| 水位线推进时机 | ETL 全流程成功后 | 采集成功 ≠ 落库成功；采集后就推进会在 DWD 失败时永久丢数 |
| 路由采样温度 | 固定 `temperature=0` | 分类任务无创造性诉求；温度不固定会出现同一问题在 sql / clarification 之间摆动 |
| 评测断言 | 断言能力，不断言实现 | TopN 可以是 `LIMIT 5`，也可以是 `RANK() OVER`，绑死写法会把正确答案判成失败 |

---

## 7. 评测与指标

三层评测，回答三个不同问题：**能不能办成（端到端）→ 办不成是哪儿的问题（路由 / 检索）**。

| 层级 | 规模 | 核心数字 |
|---|---|---|
| 路由与改写 | 16 条 × 3 次 = 48 调用 | 类型准确 100%、要素召回 100%、首轮合规 100%、稳定率 100% |
| RAG 检索 | 12 篇语料，20 条有答案 + 10 条无答案 | 混合检索 Recall@3 **100%**（BM25 90% / 向量 95%）、MRR 0.908、较 BM25 提升 **11.1%** |
| 端到端任务 | 13 条，覆盖 5 类任务，跑 2 轮 | 通过率 **100%**（两轮一致）、QA 一次通过 100%、单任务 **¥0.024 / P50 9.4s** |

两条比分数更重要的结论：

1. **排序能力 ≠ 拒答能力**。RRF 融合分数恒在 0.032 附近、不携带绝对相关性，做阈值等于掷硬币；向量余弦分才有区分度（0.682 vs 0.537）。线上方案因此定为「混合检索取结果 + 向量分判拒答」，误拒 0%、拦截 70%。
2. **评测 100% 而运营 81%**，差距本身就是结论：标准问题上能力已经稳定，瓶颈在问题澄清与审批等待，不在生成质量。

运营侧真实数据（81 个业务任务，已排除评测任务）：成功率 81.0%、QA 一次通过 76.0%、单任务 ¥0.0127、P50 11s / P95 77s。

完整归因（含 4 个「跑评测才现形」的缺陷与 5 条局限）见 [`EVAL_REPORT.md`](./EVAL_REPORT.md)。

---

## 8. 快速开始

### 前置条件

- Python 3.10+（开发环境 3.12）
- MySQL 8.0
- Node.js 18+
- DeepSeek API Key（[platform.deepseek.com](https://platform.deepseek.com)）

### 步骤

```bash
# 1. 依赖
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt  # macOS / Linux

# 2. 建库（14 张表，全部 IF NOT EXISTS，可重复执行）
mysql -u root -p < schema.sql

# 3. 配置 .env（放在项目根目录）
```

`.env` 最小配置：

| 变量 | 示例 | 说明 |
|---|---|---|
| `DB_HOST` / `DB_PORT` | `localhost` / `3306` | MySQL 连接 |
| `DB_USER` / `DB_PASSWORD` | `root` / `******` | 有建表权限的账号 |
| `DB_NAME` | `multi_agent_db` | 与 `schema.sql` 保持一致 |
| `DEEPSEEK_API_KEY` | `sk-...` | 必填，缺失时任务会失败 |
| `ENABLE_TOOL_CALLING` | `true` | tool calling 主链路开关；置 `false` 回退原生调用（故障降级用） |
| `COLLECT_INCREMENTAL` | `true` | 增量采集开关 |
| `COLLECT_LOOKBACK_DAYS` | `1` | 回看天数，补偿 T+1 退款/结算变更 |

```bash
# 4. 灌一次数据（会临时拉起本地 mock 开放平台并跑完整 ETL）
.venv/Scripts/python.exe main.py

# 5. 一键启动前后端（等 /health 就绪后自动开浏览器）
.venv/Scripts/python.exe start.py
```

- 后端 `http://localhost:8000`，接口文档 `http://localhost:8000/docs`
- 前端 `http://localhost:5173`
- 健康检查 `GET /health` 会返回调度器状态与最近一次 ETL 结果

> Windows 可直接双击 `start.bat`；Git Bash / macOS 用 `./start.sh`。

### 常用命令

```bash
# 单元测试（上下文筛选契约）
.venv/Scripts/python.exe -m unittest discover -s tests

# 三层评测（结果写 data/eval/，并按 run_id 留档到 data/eval/history/）
.venv/Scripts/python.exe -m src.evaluation.routing_eval --repeat 3
.venv/Scripts/python.exe -m src.evaluation.rag_eval
.venv/Scripts/python.exe -m src.evaluation.agent_eval            # 支持 --only E07 单跑
```

---

## 9. 目录结构

```
.
├─ main.py                  # ETL 全链路入口（采集 → ODS/DWD/DIM/DWS/ADS → 元数据同步）
├─ start.py / .bat / .sh    # 一键启动前后端
├─ schema.sql               # 14 张表建表脚本（可重复执行）
├─ config.py                # 所有可通过 .env 覆盖的配置
├─ src/
│  ├─ agents/               # 8 个 Agent + SQL 校验执行器
│  ├─ core/                 # 状态机、上下文管理、预算、重试
│  ├─ prompts/              # 各 Agent 的提示词（表结构不在此处）
│  ├─ tools/                # LangChain 工具层（只读三件套）
│  ├─ governance/           # 元数据、权限、入口、RAG、审计、导出
│  ├─ etl/                  # 采集器、增量水位线、mock 开放平台
│  ├─ service/              # 任务、会话、调度、指标
│  ├─ storage/              # MySQL 持久化
│  ├─ evaluation/           # 三层评测：routing / rag / agent
│  └─ api.py                # FastAPI 入口
├─ frontend/src/
│  ├─ App.jsx               # 壳层：侧边导航 + 顶栏 + 页面槽位
│  ├─ pages/                # 总览 / 数据接入 / 任务 / Agent / 质量 / 治理
│  └─ constants.js          # 导航与工作流步骤定义
├─ docs/screenshots/        # README 用的界面截图
├─ tests/                   # 单元测试
├─ data/
│  ├─ eval/                 # 评测结果与历史留档
│  ├─ chroma_db/            # 向量库（不入库）
│  └─ fastembed_cache/      # 语义模型缓存（不入库）
├─ STATUS.md                # 开发交接文档：进度、决策、验证记录
└─ EVAL_REPORT.md           # 评测报告：三层结果、缺陷归因、局限
```

---

## 10. 已知局限

1. **数据源是 mock 的**：本地模拟抖店开放平台，真实平台采集只留了 `DouDianCollector` 骨架；数据量 1000 行，未验证大表扫描与跨库。
2. **审批粒度偏粗**：9 条 SQL 类任务 100% 触发人工审批，门禁有效但日常使用每条都要点一下，下一步应按风险分级放行低风险查询。
3. **模型为算指标会自行引用敏感字段**：曾因 `COUNT(DISTINCT 用户ID)` 被权限拦截导致任务失败——拦截正确，但生成端应约束「非必要不查敏感字段」。
4. **评测样本量有限**：路由 16 条、RAG 30 条、端到端 13 条，可用于回归对比，不足以声称覆盖真实长尾；报告质量仍靠关键词要素 + 模型自评，未接人工评分。
5. **会话能力缺 CRUD**：会话支持列表与查看，但没有重命名 / 删除；知识库也没有按文档级联删除的端点。

---

## 11. 相关文档

- [`STATUS.md`](./STATUS.md) — 开发交接：当前进度、架构细节、关键决策与逐次验证记录
- [`EVAL_REPORT.md`](./EVAL_REPORT.md) — 三层评测报告：结果、缺陷归因、运营数据对照

---

本项目基于开源项目 [`liuchaoqi-7/DA_Multi_Agent_Workflow`](https://github.com/liuchaoqi-7/DA_Multi_Agent_Workflow) 的思路重建：母版是「Python 采集 + n8n 调度 + MySQL 数仓 + 飞书交互 + LangChain 多 Agent」，本仓库保留数仓与多 Agent 分析内核，用 FastAPI + 手写状态机 + React 运维台替换 n8n 与飞书两段。
