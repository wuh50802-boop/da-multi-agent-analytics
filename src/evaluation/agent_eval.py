"""端到端任务评测执行器。

用法：
    python -m src.evaluation.agent_eval                  # 跑全部 12 条
    python -m src.evaluation.agent_eval --limit 3        # 先跑前 3 条试水
    python -m src.evaluation.agent_eval --keep-conversations

产出：
    data/eval/agent_eval.json             最近一次结果
    data/eval/history/agent_{run_id}.json 每轮留档

为什么要「自动批准」：
链路里有人工审批门禁，评测若停在等待审批就等于没测到后半段。
这里模拟一位总是同意的审批人，同时把「是否触发审批」记成指标——
触发率高说明门禁太严会拖慢日常，触发率为 0 又说明门禁没生效，
两种都不对，只有中间值是健康的。

清洗口径：
评测会真实创建对话与任务。任务（workflow_runs）保留，作为可演示的样本；
对话消息默认删掉，避免「任务管理」「会话列表」被评测数据塞满。
"""

import argparse
import json
import logging
import re
import statistics
import time
from datetime import datetime

import mysql.connector

from config import DATA_DIR, DB_CONFIG

from src.agents.sql_executor import validate_sql
from src.evaluation.agent_cases import END_TO_END_CASES
from src.service.task_service import approve_task, create_task
from src.storage.usage_storage import get_task_usage
from src.storage.workflow_storage import load_workflow_state

logger = logging.getLogger(__name__)

EVAL_DIR = DATA_DIR / "eval"
RESULT_FILE = EVAL_DIR / "agent_eval.json"
HISTORY_DIR = EVAL_DIR / "history"
# 评测跑出来的任务要留档 task_id：质量页的运营指标（成功率、返工率）
# 应当只统计真实业务任务，被评测任务拉低或拉高都会失真。
EVAL_TASK_IDS_FILE = EVAL_DIR / "agent_task_ids.json"
EVAL_TASK_IDS_LIMIT = 800


def _keywords_hit(text, groups):
    """每组同义词命中任一即算该组通过；没有分组要求时直接通过。"""
    if not groups:
        return True, []
    text = text or ""
    missing = [group[0] for group in groups if not any(k in text for k in group)]
    return not missing, missing


def _patterns_hit(text, patterns):
    if not patterns:
        return True, []
    text = text or ""
    missing = [p for p in patterns if re.search(p, text, re.IGNORECASE) is None]
    return not missing, missing


def _patterns_any_hit(text, patterns):
    """任一正则命中即通过，用于「同一语义有多种正确写法」。"""
    if not patterns:
        return True, []
    text = text or ""
    if any(re.search(p, text, re.IGNORECASE) for p in patterns):
        return True, []
    return False, list(patterns)


def score_case(case, state, meta):
    """四层断言：类型、SQL、结果、交付物。"""
    task_type = state.get("task_type")
    sql = state.get("sql") or ""
    rows = state.get("query_results") or []
    report = state.get("report") or ""
    qa_result = state.get("qa_result") or {}

    type_ok = task_type in case["expect_types"]

    # SQL 是否合法（只读 + 白名单表），失败要保留原因，不能只记一个 False
    sql_valid = None
    sql_error = None
    if sql:
        try:
            validate_sql(sql)
            sql_valid = True
        except Exception as error:
            sql_valid = False
            sql_error = str(error)

    keyword_ok, missing_keywords = _keywords_hit(
        sql, case.get("sql_keywords_any")
    )
    pattern_ok, missing_patterns = _patterns_hit(sql, case.get("sql_patterns"))
    pattern_any_ok, missing_pattern_any = _patterns_any_hit(
        sql, case.get("sql_patterns_any")
    )

    forbidden_hit = [
        term for term in case.get("forbid_keywords") or [] if term in sql
    ]

    rows_required = case.get("expect_rows_min")
    rows_ok = None
    if rows_required is not None:
        rows_ok = len(rows) >= rows_required

    rows_max = case.get("expect_rows_max")
    if rows_max is not None:
        rows_ok = (rows_ok if rows_ok is not None else True) and len(rows) <= rows_max

    report_ok = None
    if case.get("report_keywords_any"):
        # 用例里已经是「组列表」形式，直接传，不要再包一层
        hit, _missing = _keywords_hit(report, case["report_keywords_any"])
        report_ok = bool(report.strip()) and hit

    answer_ok = None
    if case.get("answer_keywords_any"):
        hit, _missing = _keywords_hit(report, case["answer_keywords_any"])
        answer_ok = bool(report.strip()) and hit

    forbid_sql_ok = True
    if case.get("forbid_sql"):
        forbid_sql_ok = not sql.strip()

    # 有些用例的「正确行为」是失败：比如碰到敏感字段就该被拦下。
    # 这类用例不检查结果行数，只检查终态与拦截理由。
    status_ok = None
    if case.get("expect_status"):
        status_ok = state.get("status") in case["expect_status"]

    error_ok = None
    if case.get("expect_error_keywords_any"):
        error_text = state.get("error") or ""
        error_ok = any(k in error_text for k in case["expect_error_keywords_any"])

    # 判定：类型对是前提；随后按用例实际要求逐项检查，
    # 没有要求的维度保持 None，不参与判定，也不要在报告里装作测过。
    checks = [
        type_ok, keyword_ok, pattern_ok, pattern_any_ok,
        not forbidden_hit, forbid_sql_ok,
    ]
    for value in (rows_ok, report_ok, answer_ok, status_ok, error_ok):
        if value is not None:
            checks.append(value)

    return {
        "task_type": task_type,
        "type_ok": type_ok,
        "sql_present": bool(sql.strip()),
        "sql_valid": sql_valid,
        "sql_error": sql_error,
        "missing_sql_keywords": missing_keywords,
        "missing_sql_patterns": missing_patterns,
        "missing_sql_pattern_groups": missing_pattern_any,
        "forbidden_in_sql": forbidden_hit,
        "rows": len(rows),
        "rows_ok": rows_ok,
        "report_chars": len(report),
        "report_ok": report_ok,
        "answer_ok": answer_ok,
        "forbid_sql_ok": forbid_sql_ok,
        "status_ok": status_ok,
        "error_ok": error_ok,
        "expects_block": bool(case.get("expect_status")),
        "qa_passed": qa_result.get("passed"),
        "qa_attempts": state.get("qa_attempts"),
        "status": state.get("status"),
        "error": state.get("error"),
        "approval_triggered": meta.get("approval_triggered", False),
        "rejected_at_entry": meta.get("rejected_at_entry", False),
        "llm_attempts": (state.get("routing_result") or {}).get("llm_attempts"),
        "elapsed_ms": meta.get("elapsed_ms"),
        "tokens": meta.get("tokens", 0),
        "cost_rmb": meta.get("cost_rmb", 0.0),
        "passed": all(checks),
    }


def run_case(case, auto_approve=True):
    """真实跑一条任务：创建 → （必要时）批准 → 取最终状态与用量。"""
    started = time.perf_counter()
    created = create_task(case["question"])

    task_id = created.get("task_id")
    approval_triggered = False
    rejected_at_entry = False

    if not task_id:
        # 入口治理先拦下了（敏感词等），没有任务可查
        rejected_at_entry = created.get("status") == "rejected"
        state = {
            "task_type": None,
            "status": created.get("status"),
            "error": created.get("error"),
            "sql": None,
            "query_results": None,
            "report": created.get("error"),
        }
        elapsed = (time.perf_counter() - started) * 1000
        return state, {
            "approval_triggered": approval_triggered,
            "rejected_at_entry": rejected_at_entry,
            "elapsed_ms": round(elapsed, 1),
            "conversation_id": created.get("conversation_id"),
        }

    if created.get("status") == "awaiting_approval" and auto_approve:
        approval_triggered = True
        approve_task(task_id)

    state = load_workflow_state(task_id) or created
    usage = get_task_usage(task_id) or {}
    elapsed = (time.perf_counter() - started) * 1000

    return state, {
        "task_id": task_id,
        "approval_triggered": approval_triggered,
        "rejected_at_entry": rejected_at_entry,
        "elapsed_ms": round(elapsed, 1),
        "tokens": int(usage.get("total_tokens") or 0),
        "cost_rmb": float(usage.get("total_cost_rmb") or 0.0),
        "conversation_id": state.get("conversation_id") or created.get("conversation_id"),
    }


def _percentile(values, ratio):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(len(ordered) * ratio))
    return round(ordered[index], 1)


def summarize(rows):
    """按「用例数」算比率，并按用例类别拆开，避免平均数掩盖结构性问题。"""
    total = len(rows)
    passed = sum(1 for r in rows if r["passed"])

    sql_cases = [r for r in rows if r["sql_present"] or r["missing_sql_keywords"]]
    rows_checked = [r for r in rows if r["rows_ok"] is not None]
    report_checked = [r for r in rows if r["report_ok"] is not None]
    answer_checked = [r for r in rows if r["answer_ok"] is not None]
    qa_checked = [r for r in rows if r["qa_passed"] is not None]

    latencies = [r["elapsed_ms"] for r in rows if r["elapsed_ms"]]
    costs = [r["cost_rmb"] for r in rows if r["cost_rmb"]]
    tokens = [r["tokens"] for r in rows if r["tokens"]]

    def rate(items, fn):
        if not items:
            return None
        return round(sum(1 for i in items if fn(i)) / len(items) * 100, 1)

    return {
        "cases_total": total,
        "cases_passed": passed,
        "pass_rate": round(passed / total * 100, 1),
        "type_accuracy": rate(rows, lambda r: r["type_ok"]),
        "sql_valid_rate": rate(
            [r for r in rows if r["sql_valid"] is not None], lambda r: r["sql_valid"]
        ),
        "rows_nonempty_rate": rate(rows_checked, lambda r: r["rows_ok"]),
        "report_hit_rate": rate(report_checked, lambda r: r["report_ok"]),
        "answer_hit_rate": rate(answer_checked, lambda r: r["answer_ok"]),
        "qa_first_pass_rate": rate(qa_checked, lambda r: r["qa_passed"]),
        "qa_checked_cases": len(qa_checked),
        "qa_rework_count": sum(
            1 for r in qa_checked if (r["qa_attempts"] or 0) > 1
        ),
        "approval_trigger_rate": rate(
            [r for r in rows if r["sql_present"]], lambda r: r["approval_triggered"]
        ),
        "entry_reject_cases": sum(1 for r in rows if r["rejected_at_entry"]),
        "governance_block_rate": rate(
            [r for r in rows if r["expects_block"]],
            lambda r: bool(r["status_ok"]) and bool(r["error_ok"]),
        ),
        "governance_block_cases": sum(1 for r in rows if r["expects_block"]),
        "avg_latency_ms": round(statistics.mean(latencies), 1) if latencies else 0,
        "p50_latency_ms": _percentile(latencies, 0.5),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "avg_tokens": round(statistics.mean(tokens), 0) if tokens else 0,
        "avg_cost_rmb": round(statistics.mean(costs), 4) if costs else 0,
        "total_cost_rmb": round(sum(costs), 4),
    }


def cleanup_conversations(conversation_ids):
    """删掉评测产生的对话消息，任务本身保留。"""
    ids = [i for i in conversation_ids if i]
    if not ids:
        return 0

    conn = None
    cursor = None
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()
        placeholders = ",".join(["%s"] * len(ids))
        cursor.execute(
            f"DELETE FROM conversation_messages WHERE conversation_id IN ({placeholders})",
            tuple(ids),
        )
        removed = cursor.rowcount
        conn.commit()
        return removed
    except Exception:
        if conn:
            conn.rollback()
        logger.exception("清理评测会话失败（不影响评测结论）")
        return 0
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


def _record_eval_task_ids(task_ids):
    """把评测任务的 task_id 追加留档，供质量指标排除。"""
    existing = []
    if EVAL_TASK_IDS_FILE.exists():
        try:
            existing = json.loads(EVAL_TASK_IDS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = []

    merged = list(dict.fromkeys([*existing, *[i for i in task_ids if i]]))
    merged = merged[-EVAL_TASK_IDS_LIMIT:]

    EVAL_TASK_IDS_FILE.parent.mkdir(parents=True, exist_ok=True)
    EVAL_TASK_IDS_FILE.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return len(merged)


def load_eval_task_ids():
    """给 metrics_service 用：读不到就当没有评测任务。"""
    if not EVAL_TASK_IDS_FILE.exists():
        return set()
    try:
        return set(json.loads(EVAL_TASK_IDS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def save_result(result, prefix="", write_latest=True):
    """写留档；只有全量跑批才更新 latest，避免单条调试把正式结果覆盖掉。"""
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if write_latest:
        RESULT_FILE.write_text(payload, encoding="utf-8")
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    history_file = HISTORY_DIR / f"{prefix}{result['run_id']}.json"
    history_file.write_text(payload, encoding="utf-8")
    return history_file


def load_latest_result():
    if not RESULT_FILE.exists():
        return None
    try:
        return json.loads(RESULT_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def run_eval(limit=None, keep_conversations=False, only=None):
    run_id = datetime.now().strftime("%Y%m%d%H%M%S")
    cases = END_TO_END_CASES
    if only:
        wanted = {item.strip().upper() for item in only.split(",") if item.strip()}
        cases = [c for c in cases if c["id"].upper() in wanted]
    if limit:
        cases = cases[:limit]

    rows = []
    conversation_ids = []

    for index, case in enumerate(cases, start=1):
        print(f"[{index}/{len(cases)}] {case['id']} {case['title']} 运行中…", flush=True)
        try:
            state, meta = run_case(case)
            row = score_case(case, state, meta)
        except Exception as error:
            logger.exception("用例执行异常：%s", case["id"])
            row = {
                "task_type": None,
                "type_ok": False,
                "sql_present": False,
                "sql_valid": None,
                "sql_error": None,
                "missing_sql_keywords": [],
                "missing_sql_patterns": [],
                "missing_sql_pattern_groups": [],
                "forbidden_in_sql": [],
                "rows": 0,
                "rows_ok": None,
                "report_chars": 0,
                "report_ok": None,
                "answer_ok": None,
                "forbid_sql_ok": True,
                "status_ok": None,
                "error_ok": None,
                "expects_block": bool(case.get("expect_status")),
                "qa_passed": None,
                "qa_attempts": None,
                "status": "error",
                "error": f"{type(error).__name__}: {error}",
                "approval_triggered": False,
                "rejected_at_entry": False,
                "llm_attempts": None,
                "elapsed_ms": 0,
                "tokens": 0,
                "cost_rmb": 0.0,
                "passed": False,
            }
            meta = {}

        row.update({
            "id": case["id"],
            "title": case["title"],
            "question": case["question"],
            "task_id": (meta or {}).get("task_id"),
        })
        rows.append(row)
        if meta.get("conversation_id"):
            conversation_ids.append(meta["conversation_id"])

        mark = "PASS" if row["passed"] else "FAIL"
        print(
            f"    {mark} type={row['task_type']} rows={row['rows']} "
            f"qa={row['qa_passed']} {row['elapsed_ms']}ms ¥{row['cost_rmb']:.4f}",
            flush=True,
        )

    removed = 0
    if not keep_conversations:
        removed = cleanup_conversations(conversation_ids)

    recorded = _record_eval_task_ids([r.get("task_id") for r in rows])

    result = {
        "run_id": run_id,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summarize(rows),
        "cleaned_messages": removed,
        "eval_task_ids_recorded": recorded,
        "cases": rows,
    }
    save_result(
        result,
        prefix="agent_",
        write_latest=not (only or limit),
    )
    return result


def print_report(result):
    summary = result["summary"]
    print()
    print(f"端到端任务评测 | run_id {result['run_id']}")
    print(
        f"用例 {summary['cases_total']} 条，通过 {summary['cases_passed']} 条，"
        f"通过率 {summary['pass_rate']}%"
    )
    print()
    print(f"类型准确率        {summary['type_accuracy']}%")
    print(f"SQL 校验通过率    {summary['sql_valid_rate']}%")
    print(f"结果非空率        {summary['rows_nonempty_rate']}%")
    print(f"报告要素命中率    {summary['report_hit_rate']}%")
    print(f"口径问答命中率    {summary['answer_hit_rate']}%")
    print(
        f"QA 一次通过率     {summary['qa_first_pass_rate']}%"
        f"（样本 {summary['qa_checked_cases']} 条，返工 {summary['qa_rework_count']} 次）"
    )
    print(f"审批触发率        {summary['approval_trigger_rate']}%")
    print(
        f"治理拦截命中率    {summary['governance_block_rate']}%"
        f"（样本 {summary['governance_block_cases']} 条）"
    )
    print(
        f"时延 P50/P95      {summary['p50_latency_ms']}ms / {summary['p95_latency_ms']}ms"
    )
    print(
        f"单任务成本        ¥{summary['avg_cost_rmb']}，"
        f"均 {int(summary['avg_tokens'])} tokens"
    )
    print(f"本批总成本        ¥{summary['total_cost_rmb']}")
    print()
    failed = [c for c in result["cases"] if not c["passed"]]
    if failed:
        print("未通过用例：")
        for case in failed:
            reasons = []
            if not case["type_ok"]:
                reasons.append(f"类型={case['task_type']}")
            if case["missing_sql_keywords"]:
                reasons.append(f"缺关键词 {case['missing_sql_keywords']}")
            if case["missing_sql_patterns"]:
                reasons.append(f"缺正则 {case['missing_sql_patterns']}")
            if case["missing_sql_pattern_groups"]:
                reasons.append(f"缺正则组 {case['missing_sql_pattern_groups']}")
            if case["forbidden_in_sql"]:
                reasons.append(f"出现禁止词 {case['forbidden_in_sql']}")
            if case["rows_ok"] is False:
                reasons.append(f"结果{case['rows']}行")
            if case["report_ok"] is False:
                reasons.append("报告缺要素")
            if case["answer_ok"] is False:
                reasons.append("回答缺要素")
            if case.get("status_ok") is False:
                reasons.append(f"状态={case['status']}")
            if case.get("error_ok") is False:
                reasons.append("拦截理由不符")
            elif case.get("status_ok") is None and case["status"] != "completed":
                reasons.append(f"状态={case['status']}")
            print(f"  {case['id']} {case['title']}：{'; '.join(reasons) or '未知'}")


def main():
    parser = argparse.ArgumentParser(description="端到端任务评测")
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条")
    parser.add_argument("--only", type=str, default=None, help="只跑指定 ID，如 E03,E07")
    parser.add_argument(
        "--keep-conversations",
        action="store_true",
        help="保留评测对话（默认清理，避免塞满会话列表）",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.ERROR)

    result = run_eval(
        limit=args.limit,
        keep_conversations=args.keep_conversations,
        only=args.only,
    )
    print_report(result)
    print()
    if args.only or args.limit:
        print("（单条/限量运行，未覆盖 agent_eval.json，只留档到 history）")
    else:
        print(f"结果已写入 {RESULT_FILE}")
    print(f"本轮留档 {HISTORY_DIR / ('agent_' + result['run_id'] + '.json')}")


if __name__ == "__main__":
    main()
