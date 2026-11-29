import { useEffect, useState } from "react";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
  BarChart,
  Bar,
} from "recharts";
import { apiRequest, getDateQueryString, buildDashboardUrl } from "../api";

/**
 * 数据总览页：任务趋势、Token 趋势、Agent 成本排行。
 * 该页常驻挂载（切走时由父级隐藏），所以刷新与日期筛选互相独立。
 */
function OverviewPage() {
  // 保存后端返回的 Dashboard 总览数据
  const [overview, setOverview] = useState(null);

  // 保存请求是否正在进行
  const [loading, setLoading] = useState(true);

  // 保存请求错误信息
  const [error, setError] = useState("");

  // 保存后端返回的每日任务趋势数组
  const [taskTrend, setTaskTrend] = useState([]);

  // 记录趋势数据是否正在加载
  const [taskTrendLoading, setTaskTrendLoading] = useState(true);

  // 保存后端返回的每日 Token 消耗趋势数组
  const [usageTrend, setUsageTrend] = useState([]);

  // 记录每日 Token 消耗趋势数据是否正在加载
  const [usageTrendLoading, setUsageTrendLoading] = useState(true);

  // 任务趋势接口错误
  const [taskTrendError, setTaskTrendError] = useState("");

  // Token 趋势接口错误
  const [usageTrendError, setUsageTrendError] = useState("");

  // Dashboard 时间筛选
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [filterError, setFilterError] = useState("");

  // 当前已经应用到 Dashboard 的日期
  const [appliedStartDate, setAppliedStartDate] = useState("");
  const [appliedEndDate, setAppliedEndDate] = useState("");

  // Dashboard 手动刷新标识
  const [refreshKey, setRefreshKey] = useState(0);

  // 查询日期
  const handleFilter = () => {
    setFilterError("");

    if (startDate && endDate && startDate > endDate) {
      setFilterError("开始日期不能晚于结束日期");
      return;
    }

    // 将用户选择的日期应用到 Dashboard
    setAppliedStartDate(startDate);
    setAppliedEndDate(endDate);
  };

  // 重置日期
  const handleReset = () => {
    setStartDate("");
    setEndDate("");
    setFilterError("");

    // 清空已应用的筛选条件
    setAppliedStartDate("");
    setAppliedEndDate("");
  };

  // 手动刷新 Dashboard
  const handleRefresh = () => {
    setRefreshKey((prev) => prev + 1);
  };

  // 判断 Dashboard 是否正在刷新
  const isRefreshing = loading || taskTrendLoading || usageTrendLoading;

  useEffect(() => {
    // 创建请求控制器
    const controller = new AbortController();

    // 请求开始，显示加载状态
    setLoading(true);

    // 构建日期筛选参数
    const queryString = getDateQueryString(appliedStartDate, appliedEndDate);

    const url = buildDashboardUrl("overview", queryString);

    // 请求后端接口
    apiRequest(url, controller.signal, "总览请求失败")
      .then((data) => {
        setOverview(data);
        setError("");
      })
      .catch((err) => {
        // 如果请求是被主动取消的，不当作接口错误
        if (err.name === "AbortError") {
          return;
        }

        console.error("Dashboard 数据获取失败：", err);

        setOverview(null);
        setError(err.message);
      })
      .finally(() => {
        // 只有当前请求没有被取消，才结束加载状态
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });

    // 日期或刷新标识发生变化时，取消上一次请求
    return () => {
      controller.abort();
    };
  }, [appliedStartDate, appliedEndDate, refreshKey]);

  useEffect(() => {
    // 创建请求控制器
    const controller = new AbortController();

    // 开始请求，显示加载状态
    setTaskTrendLoading(true);

    // 构建日期参数
    const queryString = getDateQueryString(appliedStartDate, appliedEndDate);

    const url = buildDashboardUrl("task-trend", queryString);

    // 请求后端任务趋势接口
    apiRequest(url, controller.signal, "任务趋势请求失败")
      .then((data) => {
        setTaskTrend(data.data || []);
        setTaskTrendError("");
      })
      .catch((err) => {
        // 被主动取消的请求不算错误
        if (err.name === "AbortError") {
          return;
        }

        console.error("任务趋势数据获取失败：", err);

        setTaskTrend([]);
        setTaskTrendError(err.message);
      })
      .finally(() => {
        // 仅当前请求结束时关闭加载状态
        if (!controller.signal.aborted) {
          setTaskTrendLoading(false);
        }
      });

    // 清理上一次请求
    return () => {
      controller.abort();
    };
  }, [appliedStartDate, appliedEndDate, refreshKey]);

  useEffect(() => {
    const controller = new AbortController();

    setUsageTrendLoading(true);

    const queryString = getDateQueryString(appliedStartDate, appliedEndDate);

    const url = buildDashboardUrl("usage-trend", queryString);

    apiRequest(url, controller.signal, "Token 趋势请求失败")
      .then((data) => {
        setUsageTrend(data.data || []);
        setUsageTrendError("");
      })
      .catch((err) => {
        if (err.name === "AbortError") {
          return;
        }

        console.error("Token 趋势请求失败：", err);

        setUsageTrend([]);
        setUsageTrendError(err.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setUsageTrendLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [appliedStartDate, appliedEndDate, refreshKey]);

  return (
    <>
      <div className="welcome">
        <h1>工作流数据看板</h1>
        <p>实时了解任务执行情况、Token 消耗和 Agent 运行表现。</p>
      </div>

      {/* 时间筛选区域 */}
      <div className="filter-section">
        <div className="filter-item">
          <label>开始日期</label>
          <input
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
          />
        </div>

        <div className="filter-item">
          <label>结束日期</label>
          <input
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
        </div>

        <div className="filter-actions">
          <button
            className="filter-button primary"
            onClick={handleFilter}
          >
            查询
          </button>

          <button
            className="filter-button secondary"
            onClick={handleReset}
          >
            重置
          </button>

          <button
            className="filter-button secondary"
            onClick={handleRefresh}
            disabled={isRefreshing}
          >
            {isRefreshing ? "刷新中..." : "↻ 刷新"}
          </button>
        </div>

        {filterError && (
          <div className="filter-error">{filterError}</div>
        )}
      </div>
      {error && (
        <div className="error-message">数据加载失败：{error}</div>
      )}
      {/* 统计卡片区域 */}
      <div className="stats-grid">
        <div className="stat-card">
          <p>总任务数</p>
          <h2>
            {loading
              ? "加载中..."
              : (overview?.task_stats?.total_tasks ?? "--")}
          </h2>
          <span>累计创建的任务</span>
        </div>

        <div className="stat-card">
          <p>成功任务数</p>
          <h2>
            {loading
              ? "加载中..."
              : (overview?.task_stats?.completed_tasks ?? "--")}
          </h2>
          <span>成功完成的任务</span>
        </div>

        <div className="stat-card">
          <p>任务成功率</p>
          <h2>
            {loading
              ? "加载中..."
              : overview?.task_stats?.success_rate != null
                ? `${overview.task_stats.success_rate}%`
                : "--"}
          </h2>
          <span>成功任务 / 总任务</span>
        </div>

        <div className="stat-card">
          <p>Token 总消耗</p>
          <h2>
            {loading
              ? "加载中..."
              : (overview?.usage_stats?.total_tokens?.toLocaleString() ??
                "--")}
          </h2>
          <span>Prompt + Completion</span>
        </div>
      </div>

      <div className="chart-grid">
        {/* 每日任务趋势 */}
        <div className="chart-card">
          <h3>每日任务趋势</h3>
          <p>观察每日任务总量和执行结果变化</p>
          {taskTrendError && (
            <div className="error-message">
              任务趋势加载失败：{taskTrendError}
            </div>
          )}
          <div className="chart-container">
            {taskTrendLoading ? (
              <div className="chart-loading">加载中...</div>
            ) : taskTrendError ? null : taskTrend.length === 0 ? (
              <div className="chart-empty">
                当前日期范围内暂无任务数据
              </div>
            ) : (
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={taskTrend}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="date" />
                  <YAxis />
                  <Tooltip />
                  <Legend />

                  <Line
                    type="monotone"
                    dataKey="total_tasks"
                    name="总任务数"
                    stroke="#8884d8"
                  />

                  <Line
                    type="monotone"
                    dataKey="completed_tasks"
                    name="成功任务数"
                    stroke="#82ca9d"
                  />

                  <Line
                    type="monotone"
                    dataKey="failed_tasks"
                    name="失败任务数"
                    stroke="#ff6b6b"
                  />
                </LineChart>
              </ResponsiveContainer>
            )}
          </div>
        </div>

        {/* 每日 Token 消耗趋势 */}
        <div className="chart-card">
          <h3>每日 Token 消耗趋势</h3>
          <p>观察 Prompt Token 和 Completion Token 的每日变化</p>
          {usageTrendError && (
            <div className="error-message">
              Token 趋势加载失败：{usageTrendError}
            </div>
          )}
          <div className="chart-container">
            {usageTrendLoading ? (
              <div className="chart-loading">加载中...</div>
            ) : usageTrendError ? null : usageTrend.length === 0 ? (
              <div className="chart-empty">
                当前日期范围内暂无 Token 数据
              </div>
            ) : (
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={usageTrend}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="date" />
                  <YAxis />
                  <Tooltip />
                  <Legend />

                  <Line
                    type="monotone"
                    dataKey="prompt_tokens"
                    name="Prompt Token"
                    stroke="#4778e8"
                    strokeWidth={2}
                  />

                  <Line
                    type="monotone"
                    dataKey="completion_tokens"
                    name="Completion Token"
                    stroke="#e6a23c"
                    strokeWidth={2}
                  />

                  <Line
                    type="monotone"
                    dataKey="total_tokens"
                    name="Total Token"
                    stroke="#67c23a"
                    strokeWidth={3}
                    dot={{ r: 4 }}
                  />
                </LineChart>
              </ResponsiveContainer>
            )}
          </div>
        </div>
      </div>
      {/* Agent 成本排行 */}
      <div className="chart-card">
        <h3>Agent 成本排行</h3>
        <p>比较不同 Agent 的模型调用成本，单位：人民币（元）</p>
        {usageTrendError && (
          <div className="error-message">
            Agent 成本排行加载失败：{usageTrendError}
          </div>
        )}
        <div className="chart-container">
          {loading ? (
            <div className="chart-loading">加载中...</div>
          ) : error ? null : !overview?.agent_stats ||
            overview.agent_stats.length === 0 ? (
            <div className="chart-empty">
              当前日期范围内暂无 Agent 成本数据
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={240}>
              <BarChart
                data={overview.agent_stats}
                layout="vertical"
                margin={{ left: 30, right: 30 }}
              >
                <CartesianGrid strokeDasharray="3 3" />

                <XAxis type="number" />

                <YAxis
                  type="category"
                  dataKey="agent_name"
                  width={130}
                />

                <Tooltip
                  formatter={(value) => [
                    `¥${Number(value).toFixed(6)}`,
                    "成本",
                  ]}
                />

                <Bar
                  dataKey="total_cost_rmb"
                  name="总成本"
                  fill="#4778e8"
                  radius={[0, 6, 6, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>
    </>
  );
}

export default OverviewPage;
