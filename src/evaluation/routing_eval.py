"""多轮改写评测执行器。

用法：
    python -m src.evaluation.routing_eval                # 每条例跑 1 次
    python -m src.evaluation.routing_eval --repeat 3     # 每条例跑 3 次，看稳定性

产出：
    data/eval/routing_eval.json            最近一次结果（前端「质量与成本」页读它）
    data/eval/history/{run_id}.json        每轮留档，用于画趋势

指标口径：
- 类型准确率：路由给出的 task_type 落在期望集合内的比例
- 要素召回率：每组期望要素至少命中一个的比例（逐组汇总）
- 正则命中率：expect_patterns 命中的比例，用于抓「要素齐但方向反」
- 通过率：类型正确 **且** 要素全命中 **且** 正则全命中 **且** 没踩禁止项
- 首轮合规率：不需要格式纠错重试就通过的调用占比
- 稳定率：repeat 次结论完全一致的用例占比（用来暴露「时好时坏」）

为什么四个指标要一起看：
要素 100% 但通过率 < 100%，说明词都在、逻辑错了，问题在语义而非召回；
类型 100% 但要素低，说明路走对了、问题没读懂；
通过率高但首轮合规率低，说明一直靠重试兜底，真实延迟和成本都被低估。
单看任何一个都会把不同病因混成一个数字。
"""

import argparse
import json
import logging
import re
import time
from datetime import datetime

from config import DATA_DIR

from src.core.context_manager import build_task_summaries, select_context_tasks
from src.evaluation.routing_cases import CASES, DEFAULT_MESSAGES, HISTORY
from src.storage.usage_storage import get_task_usage

logger = logging.getLogger(__name__)

EVAL_DIR = DATA_DIR / "eval"
EVAL_RESULT_FILE = EVAL_DIR / "routing_eval.json"
EVAL_HISTORY_DIR = EVAL_DIR / "history"

# 评测消耗的用量单独打标，避免混进「单任务成本」的统计口径
EVAL_TASK_PREFIX = "eval-"


def build_case_context(case):
    """按真实链路的方式拼上下文：先筛历史任务，再交给路由 Agent"""

    summaries = build_task_summaries(HISTORY)

    return {
        "current_task": {
            "task_id": None,
            "conversation_id": "evaluation",
            "question": case["question"],
            "task_type": None,
        },
        "messages": case.get("messages", DEFAULT_MESSAGES),
        "task_history": select_context_tasks(case["question"], summaries, max_tasks=5),
        "knowledge": [],
        "metadata": {},
    }


def compact(text):
    """去掉所有空白再比较。

    模型写「净 GMV」还是「净gmv」是排版习惯，不是能力差异。
    要素匹配前统一压掉空白，避免这类假失败；
    正则断言仍用原文，因为它要自己控制空格位置（如 \\s*）。
    """
    return re.sub(r"\s+", "", text.lower())


def score_case(case, routing_result):
    """给单个用例打分：类型、要素召回、正则约束、禁止项"""

    resolved = (routing_result.get("resolved_question") or "").lower()
    compacted = compact(resolved)
    task_type = routing_result.get("task_type")

    # 第一层：同义词组，组内任一命中即算该要素保留（已去空白归一化）
    groups = case.get("expect_any") or []
    hit_groups = [
        any(compact(term) in compacted for term in group)
        for group in groups
    ]

    # 第二层：正则约束，每条都必须命中（管方向、比较符、空格差异）
    patterns = case.get("expect_patterns") or []
    hit_patterns = [
        re.search(pattern, resolved, re.IGNORECASE) is not None
        for pattern in patterns
    ]

    # 第三层：禁止项，子串与正则命中任意一条即失败
    forbidden = [term.lower() for term in case.get("forbid") or []]
    violated = [term for term in forbidden if compact(term) in compacted]

    forbidden_patterns = case.get("forbid_patterns") or []
    violated += [
        pattern for pattern in forbidden_patterns
        if re.search(pattern, resolved, re.IGNORECASE)
    ]

    type_ok = task_type in case["expect_types"]
    elements_ok = all(hit_groups) if groups else True
    patterns_ok = all(hit_patterns) if patterns else True

    return {
        "type_ok": type_ok,
        "group_total": len(groups),
        "group_hits": sum(hit_groups),
        "missing_groups": [
            group[0] for group, hit in zip(groups, hit_groups) if not hit
        ],
        "pattern_total": len(patterns),
        "pattern_hits": sum(hit_patterns),
        "missing_patterns": [
            pattern for pattern, hit in zip(patterns, hit_patterns) if not hit
        ],
        "forbid_pattern_total": len(forbidden_patterns),
        "violated": violated,
        "passed": type_ok and elements_ok and patterns_ok and not violated,
    }


def run_single(case, route_task, task_id):
    """跑一次用例，异常也转成结果，避免一条挂掉中断整批评测"""

    context = build_case_context(case)
    started_at = time.perf_counter()
    routing = {}
    error = None

    try:
        routing = route_task(context, task_id=task_id)
    except Exception as exc:
        logger.exception("评测用例失败 | %s", case["id"])
        error = f"{type(exc).__name__}: {exc}"

    elapsed_ms = round((time.perf_counter() - started_at) * 1000)

    return {
        "task_type": routing.get("task_type"),
        "resolved_question": routing.get("resolved_question"),
        "attempts": routing.get("llm_attempts"),
        "score": score_case(case, routing),
        "elapsed_ms": elapsed_ms,
        "error": error,
    }


def run_evaluation(limit=None, save=True, repeat=1):
    """跑一遍评测集，返回结果字典

    repeat > 1 时每条用例独立调用多次。
    目的不是多拿几次机会，而是量出「同一份输入会不会给出不同答案」。
    """

    # 延迟导入：让 `python -m` 之外的调用方不必承担 LLM 初始化成本
    from src.agents.supervisor import route_task

    repeat = max(1, int(repeat or 1))
    cases = CASES[:limit] if limit else CASES

    # 每轮评测用独立批次号：task_id 若固定为 eval-R01，
    # llm_usage_logs 会跨轮累加，单例成本会被历史跑批摊厚（实测翻倍）
    run_id = datetime.now().strftime("%Y%m%d%H%M%S")

    results = []
    totals = {
        "calls": 0,
        "passed": 0,
        "type_ok": 0,
        "group_hits": 0,
        "group_total": 0,
        "pattern_hits": 0,
        "pattern_total": 0,
        "first_try_passed": 0,
        "format_retried": 0,
        "elapsed_ms": 0,
        "tokens": 0,
        "cost": 0.0,
    }

    for index, case in enumerate(cases, start=1):
        runs = []

        for attempt_index in range(1, repeat + 1):
            # repeat = 1 时不加序号，保持与旧结果同样的 task_id 形态
            suffix = f"-{attempt_index}" if repeat > 1 else ""
            task_id = f"{EVAL_TASK_PREFIX}{run_id}-{case['id']}{suffix}"

            run = run_single(case, route_task, task_id)

            usage = get_task_usage(task_id) or {}
            run["cost"] = round(float(usage.get("total_cost_rmb") or 0), 6)
            run["tokens"] = int(usage.get("total_tokens") or 0)
            runs.append(run)

            totals["calls"] += 1
            totals["type_ok"] += int(run["score"]["type_ok"])
            totals["group_hits"] += run["score"]["group_hits"]
            totals["group_total"] += run["score"]["group_total"]
            totals["pattern_hits"] += run["score"]["pattern_hits"]
            totals["pattern_total"] += run["score"]["pattern_total"]
            totals["elapsed_ms"] += run["elapsed_ms"]
            totals["tokens"] += run["tokens"]
            totals["cost"] += run["cost"]

            if run["score"]["passed"]:
                totals["passed"] += 1

            if run["attempts"] == 1 and run["score"]["passed"]:
                totals["first_try_passed"] += 1

            if run["attempts"] and run["attempts"] > 1:
                totals["format_retried"] += 1

        pass_count = sum(1 for run in runs if run["score"]["passed"])
        first = runs[0]

        # 保序去重：同一问题多次运行的改写表述可能不同，都要能翻出来核对
        samples = []
        for run in runs:
            text = run["resolved_question"]
            if text and text not in samples:
                samples.append(text)

        results.append({
            "id": case["id"],
            "title": case["title"],
            "question": case["question"],
            "expect_types": sorted(case["expect_types"]),
            "task_type": first["task_type"],
            "types_seen": sorted({run["task_type"] for run in runs if run["task_type"]}),
            "resolved_question": first["resolved_question"],
            "resolved_samples": samples,
            "score": first["score"],
            "pass_count": pass_count,
            "pass_ratio": round(pass_count / repeat, 3),
            "passed": pass_count > 0,
            "stable": pass_count in (0, repeat),
            "attempts": [run["attempts"] for run in runs],
            "elapsed_ms": round(sum(run["elapsed_ms"] for run in runs) / repeat),
            "tokens": sum(run["tokens"] for run in runs),
            "cost": round(sum(run["cost"] for run in runs), 6),
            "errors": [run["error"] for run in runs if run["error"]],
        })

        case_cost = results[-1]["cost"]
        mark = "PASS" if results[-1]["passed"] else "FAIL"
        stability = f" | 稳定 {pass_count}/{repeat}" if repeat > 1 else ""

        # 失败时把原因写在同一行，避免还要去翻 JSON 才知道错在哪
        reason = ""
        if first["score"]["violated"]:
            reason = f" | 违规 {len(first['score']['violated'])} 条"
        elif first["score"]["missing_groups"] or first["score"]["missing_patterns"]:
            missing = first["score"]["missing_groups"] + first["score"]["missing_patterns"]
            reason = f" | 缺 {missing}"

        print(
            f"[{index:02d}/{len(cases)}] {mark} {case['id']} "
            f"{case['title']} | type={first['task_type']} "
            f"| 要素 {first['score']['group_hits']}/{first['score']['group_total']} "
            f"| 断言 {first['score']['pattern_hits']}/{first['score']['pattern_total']}"
            f"{stability}{reason} | ¥{case_cost:.4f}"
        )

    summary = summarize(results, totals, repeat)
    payload = {
        "run_id": run_id,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summary,
        "cases": results,
    }

    if save:
        EVAL_DIR.mkdir(parents=True, exist_ok=True)
        EVAL_RESULT_FILE.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        history_file = EVAL_HISTORY_DIR / f"{run_id}.json"
        EVAL_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        history_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        print(f"\n结果已写入 {EVAL_RESULT_FILE}")
        print(f"本轮留档 {history_file}")

    return payload


def summarize(results, totals, repeat=1):
    """汇总：比率按「调用次数」算，稳定性按「用例数」算

    口径要固定：repeat 变化时比率仍然可比，
    否则 3 次重跑的通过率会莫名其妙变成 1 次的 3 倍。
    """

    total = len(results)
    calls = totals["calls"]

    if not total or not calls:
        return {
            "total": 0,
            "repeat": repeat,
            "type_accuracy": None,
            "element_recall": None,
            "pattern_asserted_cases": 0,
            "pattern_hit_rate": None,
            "pass_rate": None,
            "first_try_rate": None,
            "format_retry_rate": None,
            "stable_rate": None,
            "avg_cost_per_call": None,
        }

    stable_cases = sum(1 for item in results if item["stable"])
    unstable = [
        {
            "id": item["id"],
            "question": item["question"],
            "pass_ratio": item["pass_ratio"],
            "types_seen": item["types_seen"],
        }
        for item in results
        if not item["stable"]
    ]

    return {
        "total": total,
        "repeat": repeat,
        "type_accuracy": round(totals["type_ok"] / calls * 100, 1),
        "element_recall": (
            round(totals["group_hits"] / totals["group_total"] * 100, 1)
            if totals["group_total"] else None
        ),
        "pattern_asserted_cases": sum(
            1 for item in results
            if item["score"]["pattern_total"] or item["score"].get("forbid_pattern_total")
        ),
        "pattern_hit_rate": (
            round(totals["pattern_hits"] / totals["pattern_total"] * 100, 1)
            if totals["pattern_total"] else None
        ),
        "pass_rate": round(totals["passed"] / calls * 100, 1),
        # 首轮就合规的比例：不依赖格式纠错重试
        "first_try_rate": round(totals["first_try_passed"] / calls * 100, 1),
        # 需要格式纠错重试的调用比例
        "format_retry_rate": round(totals["format_retried"] / calls * 100, 1),
        # 同一条用例 repeat 次结论一致的比例
        "stable_rate": round(stable_cases / total * 100, 1),
        "unstable_cases": unstable,
        "avg_latency_ms": round(totals["elapsed_ms"] / calls),
        "total_tokens": totals["tokens"],
        "total_cost": round(totals["cost"], 4),
        # 单次调用成本：repeat 变化时仍可比（avg_cost_per_case 含 N 次合计）
        "avg_cost_per_call": round(totals["cost"] / calls, 4),
        "avg_cost_per_case": round(totals["cost"] / total, 4),
        "failed_cases": [item["id"] for item in results if not item["passed"]],
        "flaky_cases": [item["id"] for item in results if not item["stable"]],
    }


def _backfill_summary(payload):
    """补齐旧结果缺失的派生字段，避免前端拿到 null 显示成 --。

    只补「可由已有字段算出」的值，不臆造原始数据。
    """

    summary = payload.get("summary")

    if not isinstance(summary, dict):
        return payload

    total = summary.get("total") or 0
    repeat = summary.get("repeat") or 1
    total_cost = summary.get("total_cost")

    if summary.get("avg_cost_per_call") is None and total and total_cost is not None:
        summary["avg_cost_per_call"] = round(total_cost / (total * repeat), 4)

    return payload


def load_latest_result():
    """读取最近一次评测结果，供 API 直接返回"""

    if not EVAL_RESULT_FILE.exists():
        return None

    try:
        payload = json.loads(EVAL_RESULT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("评测结果读取失败")
        return None

    return _backfill_summary(payload)


def load_history(limit=30):
    """读取历次评测的摘要，用于画趋势

    只取 summary 里的关键字段：完整 cases 留着占空间，
    趋势图只需要每一轮的几个比率。
    """

    if not EVAL_HISTORY_DIR.exists():
        return []

    # 只取路由评测的留档：rag_/agent_ 前缀是另外两层评测，
    # 混进同一张趋势图会把「通过率」画成完全不同的口径。
    files = sorted(
        path for path in EVAL_HISTORY_DIR.glob("*.json")
        if path.name[:1].isdigit()
    )[-limit:]
    history = []

    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("评测留档读取失败，已跳过：%s", path.name)
            continue

        summary = payload.get("summary") or {}

        history.append({
            "run_id": payload.get("run_id"),
            "generated_at": payload.get("generated_at"),
            "repeat": summary.get("repeat"),
            "pass_rate": summary.get("pass_rate"),
            "first_try_rate": summary.get("first_try_rate"),
            "type_accuracy": summary.get("type_accuracy"),
            "stable_rate": summary.get("stable_rate"),
            "avg_cost_per_case": summary.get("avg_cost_per_case"),
            "failed_cases": summary.get("failed_cases") or [],
            "flaky_cases": summary.get("flaky_cases") or [],
        })

    return history


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="多轮改写评测")
    parser.add_argument(
        "--repeat", type=int, default=1,
        help="每条用例重复次数，用于测量稳定性（默认 1）"
    )
    parser.add_argument("--limit", type=int, default=None, help="只跑前 N 条")
    parser.add_argument("--no-save", action="store_true", help="只打印不落盘")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)

    run_evaluation(
        limit=args.limit,
        save=not args.no_save,
        repeat=args.repeat,
    )
