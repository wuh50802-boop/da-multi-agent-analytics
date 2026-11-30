"""质量与成本指标聚合。

三张表拼出「AI 质量」的完整证据链：

- `workflow_runs.state_json` → QA 是否一次通过、SQL 是否被人工审批放行
- `workflow_runs.status`       → 成功 / 失败 / 被拒
- `llm_usage_logs`             → 钱花在哪个 Agent 上、单任务多少钱
- `sys_audit_log`              → 敏感字段拦截等治理事件

口径在这里统一定义，前端只负责展示，避免同一指标在两处算出两个数。
"""

import json
import logging
import math
from datetime import datetime

import mysql.connector

from config import DB_CONFIG

logger = logging.getLogger(__name__)

# 时延只统计正常任务，人工挂起/隔天续跑会把均值拉到没有意义的量级
LATENCY_MAX_SECONDS = 600

# 一次质检即通过的上限（0 次表示未触发返工）
FIRST_PASS_MAX_ATTEMPTS = 1


def _percentile(values, ratio):
    """线性插值分位数，样本少时比直接取第 N 个更稳"""

    if not values:
        return None

    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 1)

    position = (len(ordered) - 1) * ratio
    lower = math.floor(position)
    upper = math.ceil(position)

    if lower == upper:
        return round(ordered[lower], 1)

    weight = position - lower

    return round(
        ordered[lower] * (1 - weight) + ordered[upper] * weight,
        1
    )


def _error_category(error):
    """把失败原因归到可读的类别，避免同一类错误散成十几行"""

    text = str(error or "").strip()

    if not text:
        return "未知原因"

    lowered = text.lower()

    if "qa 质检未通过" in lowered or "质检未通过" in text:
        return "QA 质检未通过"

    if "denied" in lowered or "permission" in lowered:
        return "数据库权限不足"

    if "只允许执行 select" in lowered:
        return "SQL 安全校验拦截"

    if "模拟" in text:
        return "模拟故障（演示用）"

    if "incorrect datetime" in lowered:
        return "字段类型不匹配"

    # 兜底：去掉驱动层的错误码前缀，保留前 40 字
    cleaned = text.split("\n")[0]
    for prefix in ("(", ")"):
        cleaned = cleaned.replace(prefix, "")

    return cleaned[:40]


def _load_eval_task_ids():
    """评测任务要排除在运营指标之外。

    端到端评测会真实创建任务，这些任务的失败（如敏感字段被拦）
    是「预期行为」，混进成功率里会让运营数字失真、也和评测结论自相矛盾。
    """
    try:
        from src.evaluation.agent_eval import load_eval_task_ids
        return load_eval_task_ids()
    except Exception:
        logger.warning("评测任务清单读取失败，指标不排除评测任务", exc_info=True)
        return set()


def _load_states(cursor):
    """一次性取出任务状态与关键字段，避免指标计算里反复回表"""

    cursor.execute(
        """
        SELECT task_id, task_type, status, error, created_at, updated_at, state_json
        FROM workflow_runs
        """
    )

    rows = cursor.fetchall()
    tasks = []
    eval_task_ids = _load_eval_task_ids()

    for row in rows:
        if row.get("task_id") in eval_task_ids:
            continue

        state = {}

        try:
            state = json.loads(row.get("state_json") or "{}")
        except (TypeError, ValueError):
            state = {}

        tasks.append({
            "task_id": row.get("task_id"),
            "task_type": row.get("task_type"),
            "status": row.get("status"),
            "error": row.get("error"),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "qa_result": state.get("qa_result"),
            "qa_attempts": state.get("qa_attempts"),
            "sql_approved": state.get("sql_approved"),
        })

    return tasks


def get_quality_metrics():
    """返回质量与成本指标（一次查询，一次返回）"""

    connection = None
    cursor = None

    # 评测任务在成本口径里也要排除，否则「单任务成本」会被评测批次拉偏
    eval_ids = _load_eval_task_ids()
    cost_exclude_sql = ""
    cost_exclude_params = ()
    if eval_ids:
        placeholders = ",".join(["%s"] * len(eval_ids))
        cost_exclude_sql = f" AND task_id NOT IN ({placeholders})"
        cost_exclude_params = tuple(eval_ids)

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor(dictionary=True)

        tasks = _load_states(cursor)

        total = len(tasks)
        terminal = [t for t in tasks if t["status"] in ("completed", "failed", "rejected")]
        completed = [t for t in tasks if t["status"] == "completed"]
        failed = [t for t in tasks if t["status"] == "failed"]
        rejected = [t for t in tasks if t["status"] == "rejected"]

        # ---- QA：一次通过率与返工率 ----
        qa_cohort = [t for t in tasks if t["qa_attempts"] is not None]
        qa_first_pass = [
            t for t in qa_cohort
            if (t["qa_attempts"] or 0) <= FIRST_PASS_MAX_ATTEMPTS
            and t["status"] == "completed"
        ]
        qa_rework = [t for t in qa_cohort if (t["qa_attempts"] or 0) >= 2]

        # ---- 审批：人工门禁拦下了多少 ----
        approved = [t for t in tasks if t["sql_approved"] is True]
        approval_total = len(approved) + len(rejected)

        # ---- 时延：完成任务的端到端耗时 ----
        latencies = []

        for task in completed:
            if not task["created_at"] or not task["updated_at"]:
                continue

            seconds = (task["updated_at"] - task["created_at"]).total_seconds()

            if 0 <= seconds <= LATENCY_MAX_SECONDS:
                latencies.append(seconds)

        # ---- 成本：按 Agent 拆开看钱花在哪 ----
        cursor.execute(
            f"""
            SELECT agent_name,
                   COUNT(*) AS calls,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COALESCE(SUM(estimated_cost_rmb), 0) AS cost
            FROM llm_usage_logs
            WHERE task_id IS NOT NULL
              AND task_id NOT LIKE 'eval-%'
              {cost_exclude_sql}
            GROUP BY agent_name
            ORDER BY cost DESC
            """,
            cost_exclude_params,
        )

        agent_rows = cursor.fetchall()
        total_cost = sum(float(row["cost"] or 0) for row in agent_rows)
        total_calls = sum(int(row["calls"] or 0) for row in agent_rows)

        cursor.execute(
            f"""
            SELECT COUNT(DISTINCT task_id) AS tasks,
                   COALESCE(SUM(total_tokens), 0) AS tokens
            FROM llm_usage_logs
            WHERE task_id IS NOT NULL
              AND task_id NOT LIKE 'eval-%'
              {cost_exclude_sql}
            """,
            cost_exclude_params,
        )

        usage_scope = cursor.fetchone() or {}
        billable_tasks = int(usage_scope.get("tasks") or 0)
        total_tokens = int(usage_scope.get("tokens") or 0)

        agents = [
            {
                "agent": row["agent_name"],
                "calls": int(row["calls"] or 0),
                "tokens": int(row["prompt_tokens"] or 0) + int(row["completion_tokens"] or 0),
                "cost": round(float(row["cost"] or 0), 4),
                "cost_share": round(
                    float(row["cost"] or 0) / total_cost * 100, 1
                ) if total_cost else 0,
            }
            for row in agent_rows
        ]

        # ---- 失败原因分布 ----
        failure_buckets = {}

        for task in failed:
            category = _error_category(task["error"])
            failure_buckets[category] = failure_buckets.get(category, 0) + 1

        failures = [
            {"reason": reason, "count": count}
            for reason, count in sorted(
                failure_buckets.items(), key=lambda item: item[1], reverse=True
            )
        ]

        # ---- 治理事件：敏感字段拦截 ----
        cursor.execute(
            """
            SELECT COUNT(*) AS n
            FROM sys_audit_log
            WHERE event_type = 'permission' AND action LIKE '敏感字段拦截%'
            """
        )

        sensitive_blocks = int((cursor.fetchone() or {}).get("n") or 0)

        def ratio(numerator, denominator):
            if not denominator:
                return None
            return round(numerator / denominator * 100, 1)

        return {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "tasks": {
                "total": total,
                "completed": len(completed),
                "failed": len(failed),
                "rejected": len(rejected),
                "in_flight": total - len(terminal),
                "success_rate": ratio(len(completed), len(terminal)),
            },
            "qa": {
                "cohort": len(qa_cohort),
                "first_pass": len(qa_first_pass),
                "rework": len(qa_rework),
                "first_pass_rate": ratio(len(qa_first_pass), len(qa_cohort)),
                "rework_rate": ratio(len(qa_rework), len(qa_cohort)),
            },
            "approval": {
                "approved": len(approved),
                "rejected": len(rejected),
                "intercept_rate": ratio(len(rejected), approval_total),
            },
            "cost": {
                "total_cost": round(total_cost, 4),
                "total_tokens": total_tokens,
                "billable_tasks": billable_tasks,
                "calls": total_calls,
                "cost_per_task": round(total_cost / billable_tasks, 4) if billable_tasks else None,
                "tokens_per_task": round(total_tokens / billable_tasks) if billable_tasks else None,
                "agents": agents,
            },
            "latency": {
                "samples": len(latencies),
                "avg_seconds": round(sum(latencies) / len(latencies), 1) if latencies else None,
                "p50_seconds": _percentile(latencies, 0.5),
                "p95_seconds": _percentile(latencies, 0.95),
                "excluded_over_seconds": LATENCY_MAX_SECONDS,
            },
            "failures": failures,
            "governance": {
                "sensitive_blocks": sensitive_blocks,
            },
        }

    except Exception:
        logger.exception("质量指标聚合失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()
