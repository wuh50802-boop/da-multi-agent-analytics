import { useCallback, useEffect, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiRequest, API_BASE_URL } from "../api";

// 比率展示：null 表示样本不足，不能显示成 0%
const formatPercent = (value) => (value == null ? "--" : `${value}%`);

const formatMoney = (value) =>
  value == null ? "--" : `¥${Number(value).toFixed(4)}`;

const formatNumber = (value) =>
  value == null ? "--" : Number(value).toLocaleString();

/**
 * 质量与成本页：回答两个问题——「AI 到底靠不靠谱」「每单花多少钱」。
 * 所有口径都来自后端 metrics_service，前端不重复计算。
 */
function QualityPage({ active }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const loadMetrics = useCallback(async (signal) => {
    setLoading(true);
    setError("");

    try {
      const result = await apiRequest(
        `${API_BASE_URL}/metrics/quality`,
        signal,
        "质量指标加载失败",
      );

      if (!signal?.aborted) {
        setData(result);
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        setError(err.message);
      }
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!active) return undefined;

    const controller = new AbortController();
    loadMetrics(controller.signal);

    return () => controller.abort();
  }, [active, loadMetrics]);

  const metrics = data?.metrics;
  const evaluation = data?.evaluation;
  const ragEvaluation = data?.rag_evaluation;
  const agentEvaluation = data?.agent_evaluation;

  // 历次评测摘要：用来画通过率与首轮合规率的走向
  const evalHistory = evaluation?.history || [];
  const trendData = evalHistory.map((item) => ({
    label: (item.generated_at || "").slice(11, 16),
    pass_rate: item.pass_rate,
    first_try_rate: item.first_try_rate,
    repeat: item.repeat,
  }));
  const evalRepeat = evaluation?.summary?.repeat || 1;

  const kpis = metrics
    ? [
        {
          label: "QA 一次通过率",
          value: formatPercent(metrics.qa.first_pass_rate),
          hint: `${metrics.qa.first_pass} / ${metrics.qa.cohort} 个任务首次质检即通过`,
        },
        {
          label: "返工率",
          value: formatPercent(metrics.qa.rework_rate),
          hint: `${metrics.qa.rework} 个任务触发二次质检`,
        },
        {
          label: "审批拦截率",
          value: formatPercent(metrics.approval.intercept_rate),
          hint: `人工拒绝 ${metrics.approval.rejected} 条 / 审批 ${metrics.approval.approved + metrics.approval.rejected} 条`,
        },
        {
          label: "单任务成本",
          value: formatMoney(metrics.cost.cost_per_task),
          hint: `${metrics.cost.billable_tasks} 个任务共 ${formatMoney(metrics.cost.total_cost)}`,
        },
        {
          label: "P95 时延",
          value:
            metrics.latency.p95_seconds == null
              ? "--"
              : `${metrics.latency.p95_seconds}s`,
          hint: `P50 ${metrics.latency.p50_seconds ?? "--"}s · ${metrics.latency.samples} 个样本`,
        },
        {
          label: "改写通过率",
          value: evaluation ? formatPercent(evaluation.summary.pass_rate) : "--",
          hint: evaluation
            ? `${evaluation.summary.total} 条评测集 · 每条 ${evaluation.summary.repeat || 1} 次 · ${evaluation.generated_at}`
            : "尚未运行评测",
        },
        {
          label: "首轮合规率",
          value: evaluation
            ? formatPercent(evaluation.summary.first_try_rate)
            : "--",
          hint: evaluation
            ? `另有 ${formatPercent(evaluation.summary.format_retry_rate)} 的调用靠格式重试兜住`
            : "不依赖格式纠错重试的比例",
        },
        {
          label: "评测稳定率",
          value: evaluation ? formatPercent(evaluation.summary.stable_rate) : "--",
          hint: evaluation
            ? `同一条重复 ${evaluation.summary.repeat || 1} 次，结论一致的比例`
            : "多次运行结论一致的比例",
        },
      ]
    : [];

  return (
    <>
      <div className="welcome">
        <h1>质量与成本</h1>
        <p>
          用可复核的数字回答两个问题：AI 的输出靠不靠谱，每完成一单要花多少钱。
        </p>
      </div>

      <div className="quality-toolbar">
        <span>
          {metrics ? `指标生成于 ${metrics.generated_at}` : "加载中…"}
        </span>
        <button
          className="filter-button secondary"
          onClick={() => loadMetrics()}
          disabled={loading}
        >
          {loading ? "刷新中..." : "↻ 刷新"}
        </button>
      </div>

      {error && <div className="error-message">{error}</div>}

      {loading && !metrics && <div className="chart-loading">加载中...</div>}

      {metrics && (
        <>
          <div className="stats-grid quality-kpi-grid">
            {kpis.map((item) => (
              <div className="stat-card" key={item.label}>
                <p>{item.label}</p>
                <h2>{item.value}</h2>
                <span>{item.hint}</span>
              </div>
            ))}
          </div>

          <div className="quality-grid">
            {/* 成本结构 */}
            <div className="gov-card">
              <h3>成本花在哪个 Agent 上</h3>
              <p className="gov-card-hint">
                共 {formatNumber(metrics.cost.total_tokens)} token、
                {formatNumber(metrics.cost.calls)} 次模型调用
              </p>

              <div className="quality-bars">
                {metrics.cost.agents.slice(0, 8).map((agent) => (
                  <div className="quality-bar-row" key={agent.agent}>
                    <span className="quality-bar-label">{agent.agent}</span>
                    <div className="quality-bar-track">
                      <div
                        className="quality-bar-fill"
                        style={{ width: `${Math.max(agent.cost_share, 2)}%` }}
                      />
                    </div>
                    <span className="quality-bar-value">
                      {formatMoney(agent.cost)} · {agent.cost_share}%
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* 失败原因 */}
            <div className="gov-card">
              <h3>失败原因分布</h3>
              <p className="gov-card-hint">
                任务失败 {metrics.tasks.failed} 个，成功率{" "}
                {formatPercent(metrics.tasks.success_rate)}
              </p>

              {metrics.failures.length === 0 ? (
                <div className="quality-empty">暂无失败任务</div>
              ) : (
                <div className="quality-failure-list">
                  {metrics.failures.map((item) => (
                    <div className="quality-failure-item" key={item.reason}>
                      <span>{item.reason}</span>
                      <strong>{item.count}</strong>
                    </div>
                  ))}
                </div>
              )}

              <p className="gov-card-hint">
                治理拦截：敏感字段 {metrics.governance.sensitive_blocks} 次
              </p>
            </div>
          </div>

          {/* 改写评测 */}
          <div className="gov-card quality-eval">
            <h3>多轮改写评测</h3>

            {!evaluation ? (
              <p className="gov-card-hint">
                尚未运行评测。执行
                <code> python -m src.evaluation.routing_eval </code>
                后会在此展示结果。
              </p>
            ) : (
              <>
                <p className="gov-card-hint">
                  {evaluation.summary.total} 条用例 · 每条跑 {evalRepeat} 次 ·
                  运行于 {evaluation.generated_at} · 单次调用{" "}
                  {formatMoney(
                    evaluation.summary.avg_cost_per_call ??
                      evaluation.summary.avg_cost_per_case,
                  )}{" "}
                  · 平均 {evaluation.summary.avg_latency_ms} ms
                </p>

                {trendData.length > 1 && (
                  <div className="chart-container quality-trend">
                    <ResponsiveContainer width="100%" height={210}>
                      <LineChart data={trendData}>
                        <CartesianGrid strokeDasharray="3 3" />
                        <XAxis dataKey="label" />
                        <YAxis domain={[0, 100]} unit="%" />
                        <Tooltip />
                        <Legend />
                        <Line
                          type="monotone"
                          dataKey="pass_rate"
                          name="通过率"
                          stroke="#67c23a"
                          strokeWidth={2}
                          dot={{ r: 4 }}
                        />
                        <Line
                          type="monotone"
                          dataKey="first_try_rate"
                          name="首轮合规率"
                          stroke="#4778e8"
                          strokeWidth={2}
                          dot={{ r: 4 }}
                          connectNulls
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                )}

                <div className="quality-eval-summary">
                  <div>
                    <span>类型准确率</span>
                    <strong>
                      {formatPercent(evaluation.summary.type_accuracy)}
                    </strong>
                  </div>
                  <div>
                    <span>要素召回率</span>
                    <strong>
                      {formatPercent(evaluation.summary.element_recall)}
                    </strong>
                  </div>
                  <div>
                    <span>正则命中率</span>
                    <strong>
                      {formatPercent(evaluation.summary.pattern_hit_rate)}
                    </strong>
                  </div>
                  <div>
                    <span>通过率</span>
                    <strong>{formatPercent(evaluation.summary.pass_rate)}</strong>
                  </div>
                  <div>
                    <span>首轮合规率</span>
                    <strong>
                      {formatPercent(evaluation.summary.first_try_rate)}
                    </strong>
                  </div>
                  <div>
                    <span>稳定率</span>
                    <strong>
                      {formatPercent(evaluation.summary.stable_rate)}
                    </strong>
                  </div>
                </div>

                {evaluation.summary.flaky_cases?.length > 0 && (
                  <p className="gov-card-hint quality-warn">
                    多次结果不一致的用例：
                    {evaluation.summary.flaky_cases.join("、")}
                    ——说明这条链路存在随机性，单次结果不能当结论。
                  </p>
                )}

                <div className="quality-table-wrap">
                  <table className="quality-table">
                    <thead>
                      <tr>
                        <th>用例</th>
                        <th>当前提问</th>
                        <th>期望</th>
                        <th>实际</th>
                        <th>要素</th>
                        <th>断言</th>
                        <th>稳定</th>
                        <th>结论</th>
                      </tr>
                    </thead>
                    <tbody>
                      {evaluation.cases.map((item) => (
                        <tr key={item.id}>
                          <td className="quality-nowrap">{item.id}</td>
                          <td>{item.question}</td>
                          <td className="quality-nowrap">
                            {item.expect_types.join("/")}
                          </td>
                          <td className="quality-nowrap">
                            {item.types_seen?.length > 1
                              ? item.types_seen.join("/")
                              : item.task_type}
                          </td>
                          <td className="quality-nowrap">
                            {item.score.group_hits}/{item.score.group_total}
                          </td>
                          <td className="quality-nowrap">
                            {item.score.violated?.length ? (
                              <span className="quality-badge fail">违规</span>
                            ) : item.score.pattern_total ? (
                              `${item.score.pattern_hits}/${item.score.pattern_total}`
                            ) : (
                              "—"
                            )}
                          </td>
                          <td className="quality-nowrap">
                            {evalRepeat > 1 ? (
                              `${item.pass_count}/${evalRepeat}`
                            ) : (
                              "—"
                            )}
                          </td>
                          <td className="quality-nowrap">
                            <span
                              className={`quality-badge ${
                                item.score.passed ? "ok" : "fail"
                              }`}
                            >
                              {item.score.passed ? "通过" : "未通过"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>

          {/* RAG 检索评测 */}
          <div className="gov-card quality-eval">
            <h3>RAG 检索评测</h3>

            {!ragEvaluation ? (
              <p className="gov-card-hint">
                尚未运行评测。执行
                <code> python -m src.evaluation.rag_eval </code>
                后会在此展示结果。
              </p>
            ) : (
              <>
                <p className="gov-card-hint">
                  {ragEvaluation.summary.corpus_docs} 篇评测语料 /{" "}
                  {ragEvaluation.summary.corpus_chunks} 块 · 有答案{" "}
                  {ragEvaluation.summary.answered_cases} 条 · 无答案{" "}
                  {ragEvaluation.summary.no_answer_cases} 条 · top_k=
                  {ragEvaluation.summary.top_k} · 运行于{" "}
                  {ragEvaluation.generated_at}
                </p>

                <div className="quality-table-wrap">
                  <table className="quality-table">
                    <thead>
                      <tr>
                        <th>检索策略</th>
                        <th>Recall@1</th>
                        <th>Recall@3</th>
                        <th>MRR@3</th>
                        <th>均耗时</th>
                        <th>结论</th>
                      </tr>
                    </thead>
                    <tbody>
                      {ragEvaluation.summary.modes.map((item) => (
                        <tr key={item.mode}>
                          <td className="quality-nowrap">{item.mode}</td>
                          <td className="quality-nowrap">
                            {formatPercent(item.recall_at_1)}
                          </td>
                          <td className="quality-nowrap">
                            {formatPercent(item.recall_at_3)}
                          </td>
                          <td className="quality-nowrap">
                            {item.mrr_at_3.toFixed(3)}
                          </td>
                          <td className="quality-nowrap">
                            {item.avg_latency_ms} ms
                          </td>
                          <td className="quality-nowrap">
                            {item.mode === ragEvaluation.summary.best_mode ? (
                              <span className="quality-badge ok">最优</span>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {ragEvaluation.summary.refusal?.recommended && (
                  <p className="gov-card-hint">
                    拒答判定：用{" "}
                    {ragEvaluation.summary.refusal.recommended.mode} 的 top1
                    分数，阈值{" "}
                    {ragEvaluation.summary.refusal.recommended.threshold} → 拦截{" "}
                    {formatPercent(
                      ragEvaluation.summary.refusal.recommended.block_rate,
                    )}{" "}
                    的无答案问题，误拒{" "}
                    {formatPercent(
                      ragEvaluation.summary.refusal.recommended.false_reject_rate,
                    )}{" "}
                    的有答案问题。混合检索的 RRF 分数分不开有/无答案，不能直接当阈值。
                  </p>
                )}
              </>
            )}
          </div>

          {/* 端到端任务评测 */}
          <div className="gov-card quality-eval">
            <h3>端到端任务评测</h3>

            {!agentEvaluation ? (
              <p className="gov-card-hint">
                尚未运行评测。执行
                <code> python -m src.evaluation.agent_eval </code>
                后会在此展示结果。
              </p>
            ) : (
              <>
                <p className="gov-card-hint">
                  {agentEvaluation.summary.cases_total} 条真实任务 · 通过{" "}
                  {agentEvaluation.summary.cases_passed} 条 · 运行于{" "}
                  {agentEvaluation.generated_at} · 单任务{" "}
                  {formatMoney(agentEvaluation.summary.avg_cost_rmb)} /{" "}
                  {agentEvaluation.summary.p50_latency_ms} ms（P50）
                </p>

                <div className="quality-table-wrap">
                  <table className="quality-table">
                    <thead>
                      <tr>
                        <th>用例</th>
                        <th>提问</th>
                        <th>类型</th>
                        <th>结果行数</th>
                        <th>QA</th>
                        <th>耗时</th>
                        <th>成本</th>
                        <th>结论</th>
                      </tr>
                    </thead>
                    <tbody>
                      {agentEvaluation.cases.map((item) => (
                        <tr key={item.id}>
                          <td className="quality-nowrap">{item.id}</td>
                          <td>{item.question}</td>
                          <td className="quality-nowrap">{item.task_type}</td>
                          <td className="quality-nowrap">{item.rows}</td>
                          <td className="quality-nowrap">
                            {item.qa_passed === null
                              ? "—"
                              : item.qa_passed
                                ? "通过"
                                : "未过"}
                          </td>
                          <td className="quality-nowrap">
                            {(item.elapsed_ms / 1000).toFixed(1)}s
                          </td>
                          <td className="quality-nowrap">
                            {formatMoney(item.cost_rmb)}
                          </td>
                          <td className="quality-nowrap">
                            <span
                              className={`quality-badge ${
                                item.passed ? "ok" : "fail"
                              }`}
                            >
                              {item.passed ? "通过" : "未通过"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </>
      )}
    </>
  );
}

export default QualityPage;
