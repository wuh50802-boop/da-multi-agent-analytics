import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../api";
import { API_BASE_URL } from "../api";
import { WORKFLOW_STEPS } from "../constants";

/**
 * 任务管理页：任务列表、筛选、分页、详情弹窗与人工审批 / 恢复 / 重试。
 * active 由父级传入：只有当前页为任务管理时才请求列表。
 */
function TasksPage({ active }) {
  // 用于防止重复请求的锁（审批 / 拒绝 / 恢复 / 重试共用）
  const retryLockRef = useRef(false);

  // 任务列表数据
  const [taskList, setTaskList] = useState([]);

  // 任务列表加载状态
  const [taskListLoading, setTaskListLoading] = useState(false);

  // 任务列表错误信息
  const [taskListError, setTaskListError] = useState("");

  // 任务列表总数量
  const [taskTotal, setTaskTotal] = useState(0);

  // 当前选择的任务状态
  const [taskStatus, setTaskStatus] = useState("");

  // 当前选择的任务类型
  const [taskType, setTaskType] = useState("");

  // 任务操作状态
  const [taskActionLoading, setTaskActionLoading] = useState(false);
  const [taskActionError, setTaskActionError] = useState("");

  // 任务详情
  const [selectedTask, setSelectedTask] = useState(null);
  const [taskDetailLoading, setTaskDetailLoading] = useState(false);
  const [taskDetailError, setTaskDetailError] = useState("");

  // 搜索关键词
  const [taskKeyword, setTaskKeyword] = useState("");
  const [appliedKeyword, setAppliedKeyword] = useState("");

  // 当前任务列表页码
  const [currentTaskPage, setCurrentTaskPage] = useState(1);
  const [taskPageSize] = useState(10);
  const [taskTotalPages, setTaskTotalPages] = useState(0);

  // 列表刷新标识
  const [taskListRefreshKey, setTaskListRefreshKey] = useState(0);

  // 搜索任务
  const handleTaskSearch = () => {
    setCurrentTaskPage(1);
    setAppliedKeyword(taskKeyword.trim());
  };

  // 上一页
  const handlePreviousPage = () => {
    setCurrentTaskPage((prev) => Math.max(1, prev - 1));
  };

  // 下一页
  const handleNextPage = () => {
    setCurrentTaskPage((prev) => Math.min(taskTotalPages, prev + 1));
  };

  // 获取任务详情
  const handleViewTask = async (taskId) => {
    setSelectedTask(null);
    setTaskDetailError("");
    setTaskDetailLoading(true);

    try {
      const data = await apiRequest(
        `${API_BASE_URL}/tasks/${taskId}`,
        undefined,
        "任务详情请求失败",
      );

      setSelectedTask(data);
      return data;
    } catch (err) {
      console.error("任务详情获取失败：", err);
      setTaskDetailError(err.message);
      throw err;
    } finally {
      setTaskDetailLoading(false);
    }
  };

  // 关闭任务详情
  const handleCloseTaskDetail = () => {
    setSelectedTask(null);
    setTaskDetailError("");
  };

  // 审批任务
  const handleApproveTask = async (taskId) => {
    // 与 retry、resume 共用防重复提交锁
    if (retryLockRef.current) {
      return;
    }

    if (!window.confirm("确定要批准这条任务吗？")) {
      return;
    }

    retryLockRef.current = true;
    setTaskActionLoading(true);
    setTaskActionError("");

    try {
      await apiRequest(
        `${API_BASE_URL}/tasks/${taskId}/approve`,
        undefined,
        "任务审批失败",
        { method: "POST" },
      );

      // 清除旧状态筛选
      setTaskStatus("");
      setCurrentTaskPage(1);

      // 刷新任务列表
      setTaskListRefreshKey((prev) => prev + 1);

      // 重新获取原任务详情
      try {
        await handleViewTask(taskId);
      } catch (detailErr) {
        console.error("审批成功，但任务详情获取失败：", detailErr);
      }
    } catch (err) {
      console.error("任务审批失败：", err);
      setTaskActionError(err.message || "任务审批失败");
    } finally {
      retryLockRef.current = false;
      setTaskActionLoading(false);
    }
  };

  // 拒绝任务
  const handleRejectTask = async (taskId) => {
    // 与 retry、resume 共用防重复提交锁
    if (retryLockRef.current) {
      return;
    }

    if (
      !window.confirm(
        "确定要拒绝这条任务吗？拒绝后可以通过重新生成 SQL 创建新任务。",
      )
    ) {
      return;
    }

    retryLockRef.current = true;
    setTaskActionLoading(true);
    setTaskActionError("");

    try {
      await apiRequest(
        `${API_BASE_URL}/tasks/${taskId}/reject`,
        undefined,
        "任务拒绝失败",
        { method: "POST" },
      );

      // 清除旧状态筛选
      setTaskStatus("");
      setCurrentTaskPage(1);

      // 刷新任务列表
      setTaskListRefreshKey((prev) => prev + 1);

      // 重新获取原任务详情
      try {
        await handleViewTask(taskId);
      } catch (detailErr) {
        console.error("拒绝成功，但任务详情获取失败：", detailErr);
      }
    } catch (err) {
      console.error("任务拒绝失败：", err);
      setTaskActionError(err.message || "任务拒绝失败");
    } finally {
      retryLockRef.current = false;
      setTaskActionLoading(false);
    }
  };

  // 恢复执行失败任务
  const handleResumeTask = async (taskId) => {
    // 防止重复提交
    if (retryLockRef.current) {
      return;
    }

    if (!window.confirm("确定要重新执行这条失败任务吗？")) {
      return;
    }

    retryLockRef.current = true;
    setTaskActionLoading(true);
    setTaskActionError("");

    try {
      await apiRequest(
        `${API_BASE_URL}/tasks/${taskId}/resume`,
        undefined,
        "任务恢复执行失败",
        { method: "POST" },
      );
      // 清除旧状态筛选
      setTaskStatus("");
      setCurrentTaskPage(1);

      // 刷新任务列表：即使详情加载失败也能刷新
      setTaskListRefreshKey((prev) => prev + 1);

      // 恢复原任务，仍然查看原 taskId
      try {
        await handleViewTask(taskId);
      } catch (detailErr) {
        setTaskActionError(
          `任务恢复成功，但详情加载失败：${detailErr.message}`,
        );
      }
    } catch (err) {
      console.error("任务恢复执行失败：", err);
      setTaskActionError(err.message || "任务恢复执行失败");
    } finally {
      retryLockRef.current = false;
      setTaskActionLoading(false);
    }
  };

  // 重新尝试被拒绝的任务
  const handleRetryTask = async (taskId) => {
    // 防止重复提交
    if (retryLockRef.current) {
      return;
    }

    if (
      !window.confirm("确定要重新尝试这条被拒绝的任务吗？系统将重新生成 SQL。")
    ) {
      return;
    }

    retryLockRef.current = true;
    setTaskActionLoading(true);
    setTaskActionError("");

    try {
      const result = await apiRequest(
        `${API_BASE_URL}/tasks/${taskId}/retry`,
        undefined,
        "任务重新尝试失败",
        { method: "POST" },
      );

      if (!result?.task_id) {
        throw new Error("重新尝试成功，但未获取到新任务 ID");
      }

      // 清除旧状态筛选
      setTaskStatus("");
      setCurrentTaskPage(1);

      // 刷新任务列表
      setTaskListRefreshKey((prev) => prev + 1);

      // 查看新创建的任务
      try {
        await handleViewTask(result.task_id);
      } catch (detailErr) {
        setTaskActionError(
          `任务重新尝试成功，但详情加载失败：${detailErr.message}`,
        );
      }
    } catch (err) {
      console.error("任务重新尝试失败：", err);
      setTaskActionError(err.message || "任务重新尝试失败");
    } finally {
      retryLockRef.current = false;
      setTaskActionLoading(false);
    }
  };

  // 获取任务列表
  useEffect(() => {
    // 只有进入任务管理页面才请求
    if (!active) {
      return;
    }

    const controller = new AbortController();

    setTaskListLoading(true);
    setTaskListError("");

    // 构建任务列表查询参数
    const params = new URLSearchParams();

    params.append("page", String(currentTaskPage));
    params.append("page_size", String(taskPageSize));

    // 如果选择了状态，则添加状态筛选参数
    if (taskStatus) {
      params.append("status", taskStatus);
    }

    if (taskType) {
      params.append("task_type", taskType);
    }

    if (appliedKeyword.trim()) {
      params.append("keyword", appliedKeyword.trim());
    }

    const url = `${API_BASE_URL}/tasks?${params.toString()}`;

    apiRequest(url, controller.signal, "任务列表请求失败")
      .then((data) => {
        setTaskList(data.tasks || []);
        setTaskTotal(data.total || 0);
        setTaskTotalPages(data.total_pages || 0);
      })
      .catch((err) => {
        if (err.name === "AbortError") {
          return;
        }

        console.error("任务列表获取失败：", err);

        setTaskList([]);
        setTaskTotal(0);
        setTaskListError(err.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setTaskListLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [
    active,
    taskStatus,
    taskType,
    appliedKeyword,
    currentTaskPage,
    taskPageSize,
    taskListRefreshKey,
  ]);

  return (
    <div className="page-placeholder">
      <h2>任务管理</h2>
      {/* 任务状态筛选 */}
      <div className="task-filter">
        <label htmlFor="task-status">任务状态：</label>

        <select
          id="task-status"
          value={taskStatus}
          onChange={(e) => {
            setCurrentTaskPage(1);
            setTaskStatus(e.target.value);
          }}
        >
          <option value="">全部状态</option>
          <option value="pending">等待执行</option>
          <option value="running">执行中</option>
          <option value="awaiting_approval">等待审批</option>
          <option value="completed">已完成</option>
          <option value="failed">执行失败</option>
          <option value="rejected">已拒绝</option>
          <option value="budget_exceeded">超出预算</option>
        </select>
      </div>

      <div className="task-filter">
        <label htmlFor="task-type">任务类型：</label>
        <select
          id="task-type"
          value={taskType}
          onChange={(e) => {
            setCurrentTaskPage(1);
            setTaskType(e.target.value);
          }}
        >
          <option value="">全部类型</option>
          <option value="sql">SQL 查询</option>
          <option value="analysis">数据分析</option>
          <option value="chat">普通对话</option>
        </select>
      </div>

      <div className="task-search">
        <input
          type="text"
          placeholder="搜索任务 ID 或问题内容"
          value={taskKeyword}
          onChange={(e) => setTaskKeyword(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              handleTaskSearch();
            }
          }}
        />

        <button className="filter-button" onClick={handleTaskSearch}>
          搜索
        </button>
      </div>

      <p className="task-total">当前共有 {taskTotal} 条任务</p>

      {taskListLoading ? (
        <div className="chart-loading">正在加载任务列表...</div>
      ) : taskListError ? (
        <div className="error-message">
          任务列表加载失败：{taskListError}
        </div>
      ) : taskList.length === 0 ? (
        <div className="chart-empty">暂无任务数据</div>
      ) : (
        <div className="task-table-wrapper">
          <table className="task-table">
            <thead>
              <tr>
                <th>任务 ID</th>
                <th>用户问题</th>
                <th>任务类型</th>
                <th>执行状态</th>
                <th>创建时间</th>
              </tr>
            </thead>

            <tbody>
              {taskList.map((task) => (
                <tr key={task.task_id}>
                  <td>
                    <button
                      className="task-id-button"
                      onClick={() => handleViewTask(task.task_id)}
                    >
                      {task.task_id}
                    </button>
                  </td>

                  <td className="task-question">{task.question}</td>

                  <td>{task.task_type || "--"}</td>

                  <td>
                    <span
                      className={`task-status status-${task.status}`}
                    >
                      {task.status}
                    </span>
                  </td>

                  <td>{task.created_at || "--"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="task-pagination">
        <span>
          共 {taskTotal} 条记录，第 {currentTaskPage} /{" "}
          {taskTotalPages || 1} 页
        </span>

        <div className="pagination-buttons">
          <button
            className="filter-button secondary"
            onClick={handlePreviousPage}
            disabled={currentTaskPage <= 1}
          >
            上一页
          </button>

          <button
            className="filter-button secondary"
            onClick={handleNextPage}
            disabled={
              currentTaskPage >= taskTotalPages || taskTotalPages === 0
            }
          >
            下一页
          </button>
        </div>
      </div>
      {(selectedTask || taskDetailLoading || taskDetailError) && (
        <div className="task-modal-overlay">
          <div className="task-modal">
            <div className="task-modal-header">
              <h2>任务详情</h2>
              <button
                className="task-modal-close"
                onClick={handleCloseTaskDetail}
              >
                ×
              </button>
            </div>

            {taskDetailLoading && (
              <div className="task-detail-loading">
                正在加载任务详情...
              </div>
            )}

            {taskDetailError && (
              <div className="error-message">{taskDetailError}</div>
            )}

            {selectedTask && (
              <div className="task-detail-content">
                <div className="task-detail-section">
                  {/* 工作流执行进度 */}
                  <div className="task-detail-section">
                    <h3>工作流执行进度</h3>

                    <div className="workflow-step-list">
                      {WORKFLOW_STEPS.map((step, index) => {
                        const status =
                          selectedTask.steps?.[step.key] || "pending";

                        return (
                          <div className="workflow-step" key={step.key}>
                            <div
                              className={`workflow-step-icon ${status}`}
                            >
                              {status === "completed"
                                ? "✓"
                                : status === "failed"
                                  ? "!"
                                  : index + 1}
                            </div>

                            <div className="workflow-step-info">
                              <span className="workflow-step-name">
                                {step.label}
                              </span>

                              <span
                                className={`workflow-step-status ${status}`}
                              >
                                {status === "completed"
                                  ? "已完成"
                                  : status === "failed"
                                    ? "执行失败"
                                    : status === "running"
                                      ? "执行中"
                                      : "待执行"}
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                  <h3>基本信息</h3>

                  <div className="task-detail-grid">
                    <div>
                      <span>任务 ID</span>
                      <p>{selectedTask.task_id}</p>
                    </div>

                    <div>
                      <span>任务类型</span>
                      <p>{selectedTask.task_type || "--"}</p>
                    </div>

                    <div>
                      <span>任务状态</span>
                      <p>{selectedTask.status || "--"}</p>
                    </div>

                    <div>
                      <span>创建时间</span>
                      <p>{selectedTask.created_at || "--"}</p>
                    </div>
                  </div>

                  <div className="task-detail-field">
                    <span>用户问题</span>
                    <p>{selectedTask.question || "--"}</p>
                  </div>

                  {selectedTask.error && (
                    <div className="task-detail-field">
                      <span>错误信息</span>
                      <p className="task-detail-error">
                        {selectedTask.error}
                      </p>
                    </div>
                  )}
                </div>

                <div className="task-detail-section">
                  <h3>Token 与成本统计</h3>

                  <div className="task-detail-grid">
                    <div>
                      <span>Prompt Tokens（输入）</span>
                      <p>
                        {selectedTask.agent_usage?.reduce(
                          (sum, agent) =>
                            sum + (agent.prompt_tokens || 0),
                          0,
                        ) ?? "--"}
                      </p>
                    </div>

                    <div>
                      <span>Completion Tokens（输出）</span>
                      <p>
                        {selectedTask.agent_usage?.reduce(
                          (sum, agent) =>
                            sum + (agent.completion_tokens || 0),
                          0,
                        ) ?? "--"}
                      </p>
                    </div>

                    <div>
                      <span>Total Tokens（总计）</span>
                      <p>{selectedTask.usage?.total_tokens ?? "--"}</p>
                    </div>

                    <div>
                      <span>总成本（元）</span>
                      <p>
                        {selectedTask.usage?.total_cost_rmb ?? "--"}
                      </p>
                    </div>
                  </div>
                </div>

                {/* 任务操作 */}
                {selectedTask.status === "awaiting_approval" && (
                  <div className="task-detail-section">
                    <h3>任务审批</h3>

                    {taskActionError && (
                      <div className="error-message">
                        {taskActionError}
                      </div>
                    )}

                    <div className="task-action-buttons">
                      <button
                        className="filter-button"
                        disabled={taskActionLoading}
                        onClick={() =>
                          handleApproveTask(selectedTask.task_id)
                        }
                      >
                        {taskActionLoading ? "处理中..." : "批准任务"}
                      </button>

                      <button
                        className="filter-button danger"
                        disabled={taskActionLoading}
                        onClick={() =>
                          handleRejectTask(selectedTask.task_id)
                        }
                      >
                        {taskActionLoading ? "处理中..." : "拒绝任务"}
                      </button>
                    </div>
                  </div>
                )}

                {/* 失败任务恢复与运行中任务接管 */}
                {selectedTask.status === "failed" && (
                  <div className="task-detail-section">
                    <h3>失败任务恢复</h3>

                    {taskActionError && (
                      <div className="error-message">
                        {taskActionError}
                      </div>
                    )}

                    <div className="task-action-buttons">
                      <button
                        className="filter-button"
                        disabled={taskActionLoading}
                        onClick={() =>
                          handleResumeTask(selectedTask.task_id)
                        }
                      >
                        {taskActionLoading ? "处理中..." : "重新执行"}
                      </button>
                    </div>
                  </div>
                )}

                {selectedTask.status === "running" && (
                  <div className="task-detail-section">
                    <h3>运行中任务</h3>

                    {taskActionError && (
                      <div className="error-message">
                        {taskActionError}
                      </div>
                    )}

                    {Boolean(selectedTask.lease_expired) ? (
                      <>
                        <p>任务租约已过期，可以尝试接管执行。</p>

                        <div className="task-action-buttons">
                          <button
                            className="filter-button"
                            disabled={taskActionLoading}
                            onClick={() =>
                              handleResumeTask(selectedTask.task_id)
                            }
                          >
                            {taskActionLoading
                              ? "处理中..."
                              : "尝试接管执行"}
                          </button>
                        </div>
                      </>
                    ) : (
                      <p>
                        任务正在执行中，当前租约尚未过期，暂不可接管。
                      </p>
                    )}
                  </div>
                )}

                {/* 被拒绝任务：重新生成 SQL */}
                {selectedTask.status === "rejected" && (
                  <div className="task-detail-section">
                    <h3>重新生成 SQL</h3>

                    {taskActionError && (
                      <div className="error-message">
                        {taskActionError}
                      </div>
                    )}

                    <div className="task-action-buttons">
                      <button
                        className="filter-button"
                        disabled={taskActionLoading}
                        onClick={() =>
                          handleRetryTask(selectedTask.task_id)
                        }
                      >
                        {taskActionLoading
                          ? "处理中..."
                          : "重新生成 SQL"}
                      </button>
                    </div>
                  </div>
                )}

                {/* SQL 执行信息 */}
                <div className="task-detail-section">
                  <h3>SQL 执行信息</h3>

                  <div className="task-detail-field">
                    <span>SQL 审批状态</span>
                    <p>
                      {selectedTask.sql_approved === true
                        ? "已批准"
                        : selectedTask.sql_approved === false
                          ? "未批准"
                          : "--"}
                    </p>
                  </div>

                  <div className="task-detail-field">
                    <span>SQL 语句</span>
                    {selectedTask.sql ? (
                      <pre className="task-sql-code">
                        {selectedTask.sql}
                      </pre>
                    ) : (
                      <p>暂无 SQL 语句</p>
                    )}
                  </div>
                </div>

                {/* SQL 查询结果 */}
                <div className="task-detail-section">
                  <h3>SQL 查询结果</h3>

                  {selectedTask.query_results?.length > 0 ? (
                    <div className="task-result-wrapper">
                      <table className="task-table">
                        <thead>
                          <tr>
                            {Object.keys(
                              selectedTask.query_results[0],
                            ).map((key) => (
                              <th key={key}>{key}</th>
                            ))}
                          </tr>
                        </thead>

                        <tbody>
                          {selectedTask.query_results.map(
                            (row, index) => (
                              <tr key={index}>
                                {Object.keys(
                                  selectedTask.query_results[0],
                                ).map((key) => (
                                  <td key={key}>
                                    {row[key] === null ||
                                    row[key] === undefined
                                      ? "--"
                                      : String(row[key])}
                                  </td>
                                ))}
                              </tr>
                            ),
                          )}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p>暂无查询结果</p>
                  )}
                </div>

                {/* QA 质量检查 */}
                <div className="task-detail-section">
                  <h3>QA 质量检查</h3>

                  {selectedTask.qa_result ? (
                    <>
                      <div className="task-detail-field">
                        <span>检查结果</span>
                        <p
                          className={
                            selectedTask.qa_result.passed
                              ? "qa-status-passed"
                              : "qa-status-failed"
                          }
                        >
                          {selectedTask.qa_result.passed
                            ? "检查通过"
                            : "检查未通过"}
                        </p>
                      </div>

                      <div className="task-detail-field">
                        <span>检查总结</span>
                        <p>{selectedTask.qa_result.summary || "--"}</p>
                      </div>

                      <div className="task-detail-field">
                        <span>发现的问题</span>

                        {selectedTask.qa_result.issues?.length > 0 ? (
                          <ul className="qa-list">
                            {selectedTask.qa_result.issues.map(
                              (issue, index) => (
                                <li key={index}>{issue}</li>
                              ),
                            )}
                          </ul>
                        ) : (
                          <p>未发现问题</p>
                        )}
                      </div>

                      <div className="task-detail-field">
                        <span>改进建议</span>

                        {selectedTask.qa_result.suggestions?.length >
                        0 ? (
                          <ul className="qa-list">
                            {selectedTask.qa_result.suggestions.map(
                              (suggestion, index) => (
                                <li key={index}>{suggestion}</li>
                              ),
                            )}
                          </ul>
                        ) : (
                          <p>暂无改进建议</p>
                        )}
                      </div>
                    </>
                  ) : (
                    <p>暂无质量检查结果</p>
                  )}
                </div>

                {/* 分析报告 */}
                <div className="task-detail-section">
                  <h3>分析报告</h3>

                  {selectedTask.report ? (
                    <div className="task-report-content">
                      {typeof selectedTask.report === "string" ? (
                        <div className="task-report-text">
                          {selectedTask.report}
                        </div>
                      ) : (
                        <pre className="task-report-json">
                          {JSON.stringify(selectedTask.report, null, 2)}
                        </pre>
                      )}
                    </div>
                  ) : (
                    <p>当前任务没有生成分析报告</p>
                  )}
                </div>

                <div className="task-detail-section">
                  <h3>Agent 使用统计</h3>

                  {selectedTask.agent_usage?.length > 0 ? (
                    <table className="task-table">
                      <thead>
                        <tr>
                          <th>Agent</th>
                          <th>调用次数</th>
                          <th>Prompt Tokens</th>
                          <th>Completion Tokens</th>
                          <th>Total Tokens</th>
                          <th>成本（元）</th>
                        </tr>
                      </thead>

                      <tbody>
                        {selectedTask.agent_usage.map((agent) => (
                          <tr key={agent.agent_name}>
                            <td>{agent.agent_name}</td>
                            <td>--</td>
                            <td>{agent.prompt_tokens}</td>
                            <td>{agent.completion_tokens}</td>
                            <td>{agent.total_tokens}</td>
                            <td>{agent.total_cost_rmb}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <p>暂无 Agent 使用统计</p>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default TasksPage;
