"""RAG 检索评测执行器。

用法：
    python -m src.evaluation.rag_eval                 # 三策略全跑，跑完自动清理评测语料
    python -m src.evaluation.rag_eval --keep-corpus   # 保留语料，便于手工翻检索结果
    python -m src.evaluation.rag_eval --top-k 5       # 指定召回条数

产出：
    data/eval/rag_eval.json               最近一次结果（前端「质量与成本」页读它）
    data/eval/history/{run_id}.json       每轮留档

指标口径（分母是「用例数」，不是「调用数」）：
- Recall@1 / Recall@3：正确文档出现在第 1 位 / 前 3 位的用例占比
- MRR@3：正确文档排名的倒数均值，排在第 4 位及以后记 0
- 无答案拒答信号：库里没有答案的问题，其 top1 分数越低越安全；
  与有答案用例的 top1 中位数对比，可以算出建议拒答阈值。

为什么一定要有「无答案」用例：
只测能答的问题，检索器永远显得很好——它总能返回 3 条，看起来都相关。
真实场景里用户会问库里没有的东西，这时系统应当说「没查到」而不是硬凑，
所以必须同时观测「该高的高、该低的低」，否则指标只能证明它会返回结果。
"""

import argparse
import json
import logging
import statistics
import time
from datetime import datetime

import mysql.connector

from config import DATA_DIR, DB_CONFIG

from src.governance import rag, vector_db
from src.evaluation.rag_cases import EVAL_DOCS, NO_ANSWER_CASES, RAG_CASES

logger = logging.getLogger(__name__)

EVAL_DIR = DATA_DIR / "eval"
RESULT_FILE = EVAL_DIR / "rag_eval.json"
HISTORY_DIR = EVAL_DIR / "history"

# 评测语料的标记：靠它做幂等清理，避免中途失败留下垃圾文档
EVAL_SOURCE_TYPE = "eval"

MODES = ("bm25", "vector", "hybrid")


def _connect():
    return mysql.connector.connect(**DB_CONFIG)


def cleanup_eval_docs():
    """删除所有 source_type=eval 的文档及其切块、向量。

    幂等：没有残留时是空操作。启动时也调一次，
    防止上一次跑批异常退出后把评测语料留在生产库里污染检索。
    """
    conn = None
    cursor = None
    removed = 0
    try:
        conn = _connect()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT doc_id FROM sys_knowledge_docs WHERE source_type = %s",
            (EVAL_SOURCE_TYPE,),
        )
        doc_ids = [row[0] for row in cursor.fetchall()]
        if not doc_ids:
            return 0

        for doc_id in doc_ids:
            try:
                vector_db.delete_doc(doc_id)
            except Exception:
                logger.warning("删除向量失败：%s（检索时将自动重建）", doc_id)
            cursor.execute(
                "DELETE FROM sys_knowledge_chunks WHERE doc_id = %s", (doc_id,)
            )
            cursor.execute(
                "DELETE FROM sys_knowledge_docs WHERE doc_id = %s", (doc_id,)
            )
            removed += 1
        conn.commit()
    except Exception:
        if conn:
            conn.rollback()
        logger.exception("清理评测语料失败")
        raise
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
    return removed


def prepare_corpus():
    """写入评测语料，返回 key -> {doc_id, title, chunks} 与建库耗时。"""
    cleanup_eval_docs()

    started = time.perf_counter()
    corpus = {}
    for doc in EVAL_DOCS:
        result = rag.upload_document(
            doc["title"],
            doc["content"],
            source_type=EVAL_SOURCE_TYPE,
            # 固定 ID：随机 ID 会让 BM25 语料顺序每次不同，
            # 分数并列时排序跟着变，评测结果就不可复现。
            doc_id=f"EVAL-{doc['key']}",
        )
        corpus[doc["key"]] = {
            "doc_id": result["doc_id"],
            "title": doc["title"],
            "chunks": result["chunk_count"],
            "embedding_model": result["embedding_model"],
        }
    build_seconds = round(time.perf_counter() - started, 2)
    return corpus, build_seconds


def _title_matches(title, candidates):
    return any(term in (title or "") for term in candidates)


def _rank_of_correct(hits, candidates):
    """正确文档第一次出现的名次；没出现返回 None。"""
    for rank, hit in enumerate(hits, start=1):
        if _title_matches(hit.get("title"), candidates):
            return rank
    return None


def sweep_threshold(answered_scores, no_answer_scores):
    """扫一遍拒答阈值，找「少误杀、多拦截」的平衡点。

    做法：把有答案用例的 top1 分数按分位切出候选阈值，
    对每个阈值算两个比例——
      误拒率：有答案问题被判定为「没查到」的比例（越高越糟）
      拦截率：无答案问题被正确判定为「没查到」的比例（越高越好）
    规则：在误拒率不超过 10% 的前提下，取拦截率最高的那个阈值。
    没有可用阈值时（两种分数分不开）返回 None，不要硬给一个数。
    """
    if not answered_scores or not no_answer_scores:
        return None

    ordered = sorted(answered_scores)
    # 候选只取低分位：规则要求误拒不超过 10%，
    # 阈值定在 10% 分位以上必然违反，不用算。
    candidates = sorted({
        ordered[min(len(ordered) - 1, int(len(ordered) * p / 100))]
        for p in range(0, 11)
    })

    best = None
    for threshold in candidates:
        # 低于阈值视为「没查到」而拒答：
        # 有答案的被拒 = 误拒（越少越好），无答案的被拒 = 拦截成功（越多越好）
        false_reject = sum(s < threshold for s in answered_scores) / len(answered_scores)
        blocked = sum(s < threshold for s in no_answer_scores) / len(no_answer_scores)
        if false_reject <= 0.10 and (best is None or blocked > best["block_rate"]):
            best = {
                "threshold": round(threshold, 6),
                "false_reject_rate": round(false_reject * 100, 1),
                "block_rate": round(blocked * 100, 1),
            }

    if best is None:
        return None

    # 区分度太低时阈值没有实用价值：比如 RRF 分数只在 0.032 附近浮动，
    # 把阈值定在这里等于掷硬币，必须如实标出来。
    answered_median = statistics.median(answered_scores)
    no_answer_median = statistics.median(no_answer_scores)
    gap = (
        (answered_median - no_answer_median) / answered_median
        if answered_median > 0 else 0.0
    )
    best["score_gap_ratio"] = round(gap, 3)
    best["usable"] = gap >= 0.10
    return best


def evaluate_mode(mode, top_k):
    """跑完一种检索策略的全部用例。"""
    rows = []
    latencies = []

    for case in RAG_CASES:
        started = time.perf_counter()
        hits = rag.retrieve(case["query"], top_k=top_k, mode=mode)
        latencies.append((time.perf_counter() - started) * 1000)

        rank = _rank_of_correct(hits, case["expect_title_any"])
        rows.append({
            "id": case["id"],
            "query": case["query"],
            "rank": rank,
            "hit_top1": rank == 1,
            "hit_top3": rank is not None and rank <= min(3, top_k),
            "reciprocal_rank": (1.0 / rank) if rank and rank <= top_k else 0.0,
            "top1_title": hits[0]["title"] if hits else None,
            "top1_score": round(hits[0]["score"], 6) if hits else 0.0,
        })

    no_answer = []
    for case in NO_ANSWER_CASES:
        hits = rag.retrieve(case["query"], top_k=top_k, mode=mode)
        no_answer.append({
            "id": case["id"],
            "query": case["query"],
            "top1_title": hits[0]["title"] if hits else None,
            "top1_score": round(hits[0]["score"], 6) if hits else 0.0,
        })

    answered = len(rows)
    recall_1 = sum(r["hit_top1"] for r in rows) / answered * 100
    recall_3 = sum(r["hit_top3"] for r in rows) / answered * 100
    mrr = statistics.mean(r["reciprocal_rank"] for r in rows)

    # 不过滤 0 分：BM25 对完全不相关的词给 0 分，0 恰恰是「该拒答」的信号，
    # 过滤掉会把分母缩小、把拦截率算高。
    answered_top1 = [r["top1_score"] for r in rows]
    no_answer_top1 = [c["top1_score"] for c in no_answer]

    answered_median = statistics.median(answered_top1) if answered_top1 else 0.0
    no_answer_median = statistics.median(no_answer_top1) if no_answer_top1 else 0.0

    return {
        "mode": mode,
        "recall_at_1": round(recall_1, 1),
        "recall_at_3": round(recall_3, 1),
        "mrr_at_3": round(mrr, 3),
        "avg_latency_ms": round(statistics.mean(latencies), 1),
        "p95_latency_ms": round(
            sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)], 1
        ),
        "answered_top1_score_median": round(answered_median, 6),
        "no_answer_top1_score_median": round(no_answer_median, 6),
        "threshold": sweep_threshold(answered_top1, no_answer_top1),
        "cases": rows,
        "no_answer_cases": no_answer,
    }


def _pick_refusal_mode(mode_results):
    """挑一个能用于拒答判定的模式。

    优先向量语义分数：余弦分数跨语料可比、含义稳定，能迁移到新文档；
    BM25 分数受文档长度与词频影响，换个语料阈值就失效，
    只在前者不可用时兜底。RRF 融合分数不携带绝对相关性，永远不选。
    """
    priority = {"vector": 0, "bm25": 1}
    usable = [
        r for r in mode_results
        if r.get("threshold") and r["threshold"].get("usable")
    ]
    if not usable:
        return None
    best = min(
        usable,
        key=lambda r: (
            priority.get(r["mode"], 9),
            -r["threshold"]["score_gap_ratio"],
        ),
    )
    return {
        "mode": best["mode"],
        "threshold": best["threshold"]["threshold"],
        "block_rate": best["threshold"]["block_rate"],
        "false_reject_rate": best["threshold"]["false_reject_rate"],
        "score_gap_ratio": best["threshold"]["score_gap_ratio"],
    }


def summarize(mode_results, corpus, build_seconds, top_k):
    """给一份人看的结论，并把「哪个策略最好」写进结果。"""
    best = max(mode_results, key=lambda r: (r["recall_at_3"], r["mrr_at_3"]))
    baseline = next((r for r in mode_results if r["mode"] == "bm25"), None)

    lift = None
    if baseline and baseline["recall_at_3"] > 0:
        lift = round(
            (best["recall_at_3"] - baseline["recall_at_3"])
            / baseline["recall_at_3"] * 100, 1
        )

    return {
        "mode_count": len(mode_results),
        "answered_cases": len(RAG_CASES),
        "no_answer_cases": len(NO_ANSWER_CASES),
        "corpus_docs": len(corpus),
        "corpus_chunks": sum(d["chunks"] for d in corpus.values()),
        "corpus_build_seconds": build_seconds,
        "embedding_model": next(
            (d["embedding_model"] for d in corpus.values()), "unknown"
        ),
        "top_k": top_k,
        "best_mode": best["mode"],
        "best_recall_at_3": best["recall_at_3"],
        "recall_lift_vs_bm25_pct": lift,
        # 拒答能力单列：检索准不准和敢不敢说「没查到」是两件事。
        # 注意拒答看的是「分数能不能分开」，和排序能力不是一回事，
        # 所以推荐模式未必等于最佳排序模式（RRF 分数就分不开）。
        "refusal": {
            "by_mode": [
                {
                    "mode": r["mode"],
                    "threshold": r["threshold"],
                }
                for r in mode_results
            ],
            "recommended": _pick_refusal_mode(mode_results),
        },
        "modes": mode_results,
    }


def save_result(result, prefix="rag_"):
    """留档加 rag_ 前缀，避免和路由评测的 history 混在一起画趋势。"""
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    RESULT_FILE.write_text(payload, encoding="utf-8")
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    history_file = HISTORY_DIR / f"{prefix}{result['run_id']}.json"
    history_file.write_text(payload, encoding="utf-8")
    return history_file


def load_latest_result():
    """前端读这个：不存在时返回 None，不要让接口 500。"""
    if not RESULT_FILE.exists():
        return None
    try:
        return json.loads(RESULT_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def print_report(result):
    print()
    print(f"RAG 检索评测 | run_id {result['run_id']}")
    print(
        f"语料 {result['summary']['corpus_docs']} 篇 / "
        f"{result['summary']['corpus_chunks']} 块，"
        f"有答案 {result['summary']['answered_cases']} 条，"
        f"无答案 {result['summary']['no_answer_cases']} 条，"
        f"top_k={result['summary']['top_k']}"
    )
    print()
    print(f"{'模式':<10}{'Recall@1':>10}{'Recall@3':>10}{'MRR@3':>8}"
          f"{'均耗时ms':>10}{'有答案top1':>12}{'无答案top1':>12}")
    for row in result["summary"]["modes"]:
        print(
            f"{row['mode']:<10}{row['recall_at_1']:>9.1f}%"
            f"{row['recall_at_3']:>9.1f}%{row['mrr_at_3']:>8.3f}"
            f"{row['avg_latency_ms']:>10.1f}"
            f"{row['answered_top1_score_median']:>12.4f}"
            f"{row['no_answer_top1_score_median']:>12.4f}"
        )
    print()
    print(
        f"最佳策略：{result['summary']['best_mode']}"
        f"（Recall@3 {result['summary']['best_recall_at_3']}%），"
        f"相对 BM25 提升 {result['summary']['recall_lift_vs_bm25_pct']}%"
    )
    for row in result["summary"]["modes"]:
        missed = [c["id"] for c in row["cases"] if not c["hit_top3"]]
        if missed:
            print(f"  {row['mode']} 未命中：{', '.join(missed)}")

    refusal = result["summary"]["refusal"]
    print()
    for item in refusal["by_mode"]:
        threshold = item["threshold"]
        if not threshold:
            print(f"拒答阈值（{item['mode']}）：样本不足，无法评估")
            continue
        mark = "可用" if threshold["usable"] else "不可用（分数分不开）"
        print(
            f"拒答阈值（{item['mode']}）：{threshold['threshold']} → "
            f"拦截无答案 {threshold['block_rate']}%，"
            f"误拒有答案 {threshold['false_reject_rate']}%，"
            f"区分度 {threshold['score_gap_ratio']}，{mark}"
        )
    recommended = refusal.get("recommended")
    if recommended:
        print(
            f"建议：用 {recommended['mode']} 的 top1 分数做拒答判定，"
            f"阈值 {recommended['threshold']}"
        )
    else:
        print("建议：三种模式的分数都分不开有/无答案，拒答需另设模型或规则")


def run_eval(top_k=5, modes=MODES, keep_corpus=False):
    run_id = datetime.now().strftime("%Y%m%d%H%M%S")
    logger.warning("开始 RAG 评测：run_id=%s", run_id)

    corpus, build_seconds = prepare_corpus()
    try:
        mode_results = [evaluate_mode(mode, top_k) for mode in modes]
    finally:
        if keep_corpus:
            logger.warning("按 --keep-corpus 保留评测语料，请手动清理")
        else:
            removed = cleanup_eval_docs()
            logger.warning("已清理评测语料 %s 篇", removed)

    result = {
        "run_id": run_id,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": summarize(mode_results, corpus, build_seconds, top_k),
    }
    save_result(result)
    return result


def main():
    parser = argparse.ArgumentParser(description="RAG 检索评测")
    parser.add_argument("--top-k", type=int, default=5, help="召回条数（默认 5）")
    parser.add_argument(
        "--keep-corpus", action="store_true", help="保留评测语料，便于手工检查"
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.ERROR)

    result = run_eval(top_k=args.top_k, keep_corpus=args.keep_corpus)
    print_report(result)
    print()
    print(f"结果已写入 {RESULT_FILE}")
    print(f"本轮留档 {HISTORY_DIR / ('rag_' + result['run_id'] + '.json')}")


if __name__ == "__main__":
    main()
