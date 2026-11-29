import { useState } from "react";
import { apiRequest } from "../api";
import { API_BASE_URL } from "../api";
import { WORKFLOW_STEPS } from "../constants";

/**
 * Agent 分析页：左侧对话、右侧任务执行详情。
 * 该页常驻挂载以保留会话内容，切走时由父级隐藏。
 */
function AgentsPage() {
  // Agent 对话状态
  const [agentInput, setAgentInput] = useState("");
  const [agentMessages, setAgentMessages] = useState([]);
  const [agentConversationId, setAgentConversationId] = useState(null);
  const [agentTask, setAgentTask] = useState(null);
  const [agentSending, setAgentSending] = useState(false);
  const [agentActionLoading, setAgentActionLoading] = useState(false);
  const [agentError, setAgentError] = useState("");

  // 根据任务详情生成 Agent 回复
  const buildAgentReply = (task) => {
    if (task.status === "awaiting_approval") {
      return "分析任务已生成 SQL，等待你审批后继续执行。";
    }

    if (task.status === "completed") {
      if (typeof task.report === "string") return task.report;
      if (task.report) return JSON.stringify(task.report, null, 2);
      return "分析任务已完成，请查看右侧的执行结果。";
    }

    if (task.status === "failed") {
      return `任务执行失败：${task.error || "暂未提供错误信息"}`;
    }

    if (task.status === "rejected") {
      return "本次 SQL 执行已被拒绝。";
    }

    return `任务当前状态：${task.status || "处理中"}`;
  };

  // 发送 Agent 问题
  const handleAgentSend = async () => {
    const question = agentInput.trim();

    if (!question || agentSending) return;

    setAgentMessages((prev) => [
      ...prev,
      {
        id: `user-${Date.now()}`,
        role: "user",
        content: question,
      },
    ]);

    setAgentInput("");
    setAgentError("");
    setAgentSending(true);
    setAgentTask(null);

    try {
      // 创建 Agent 工作流任务
      const result = await apiRequest(
        `${API_BASE_URL}/chat`,
        undefined,
        "Agent 请求失败",
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            question,
            conversation_id: agentConversationId,
          }),
        },
      );

      setAgentConversationId(result.conversation_id);

      // 获取完整任务详情
      const detail = await apiRequest(
        `${API_BASE_URL}/tasks/${result.task_id}`,
        undefined,
        "获取 Agent 任务详情失败",
      );

      setAgentTask(detail);

      setAgentMessages((prev) => [
        ...prev,
        {
          id: `agent-${result.task_id}`,
          role: "assistant",
          taskId: result.task_id,
          content: buildAgentReply(detail),
        },
      ]);
    } catch (err) {
      setAgentError(err.message);
      setAgentMessages((prev) => [
        ...prev,
        {
          id: `error-${Date.now()}`,
          role: "assistant",
          content: `请求出现错误：${err.message}`,
        },
      ]);
    } finally {
      setAgentSending(false);
    }
  };

  // Agent SQL 审批与拒绝
  const handleAgentDecision = async (action) => {
    if (!agentTask?.task_id || agentActionLoading) return;

    setAgentActionLoading(true);
    setAgentError("");

    try {
      await apiRequest(
        `${API_BASE_URL}/tasks/${agentTask.task_id}/${action}`,
        undefined,
        action === "approve" ? "SQL 审批失败" : "SQL 拒绝失败",
        { method: "POST" },
      );

      const detail = await apiRequest(
        `${API_BASE_URL}/tasks/${agentTask.task_id}`,
        undefined,
        "刷新任务详情失败",
      );

      setAgentTask(detail);

      setAgentMessages((prev) =>
        prev.map((message) =>
          message.taskId === detail.task_id
            ? { ...message, content: buildAgentReply(detail) }
            : message,
        ),
      );
    } catch (err) {
      setAgentError(err.message);
    } finally {
      setAgentActionLoading(false);
    }
  };

  // 开始新对话
  const handleNewAgentConversation = () => {
    setAgentMessages([]);
    setAgentConversationId(null);
    setAgentTask(null);
    setAgentInput("");
    setAgentError("");
  };

  return (
    <div className="agent-workspace">
      {/* 左侧对话区域 */}
      <div className="agent-chat-panel">
        <div className="agent-panel-header">
          <div>
            <h2>数据分析 Agent</h2>
            <p>向多个智能体提问，完成数据分析任务</p>
          </div>

          <button
            className="agent-new-chat"
            onClick={handleNewAgentConversation}
            disabled={agentSending || agentActionLoading}
          >
            + 新建对话
          </button>
        </div>

        <div className="agent-message-list">
          {agentMessages.length === 0 && (
            <div className="agent-empty">
              <div className="agent-empty-icon">✦</div>
              <h3>你好，我是数据分析 Agent</h3>
              <p>
                你可以直接提出数据分析问题，我会调用相应的 Agent
                完成任务。
              </p>
              <div className="agent-examples">
                <button
                  onClick={() =>
                    setAgentInput("请介绍一下当前数据分析中台的功能")
                  }
                >
                  介绍数据分析中台
                </button>
                <button
                  onClick={() =>
                    setAgentInput("帮我分析最近一段时间的业务数据表现")
                  }
                >
                  分析业务数据表现
                </button>
              </div>
            </div>
          )}

          {agentMessages.map((message) => (
            <div
              key={message.id}
              className={`agent-message ${message.role}`}
            >
              <div className="agent-message-avatar">
                {message.role === "user" ? "我" : "AI"}
              </div>
              <div className="agent-message-content">
                <div className="agent-message-role">
                  {message.role === "user" ? "你" : "数据分析 Agent"}
                </div>
                <pre>{message.content}</pre>
              </div>
            </div>
          ))}

          {agentSending && (
            <div className="agent-thinking">
              <span className="agent-loading-dot"></span>
              Agent 正在处理你的问题，请稍候……
            </div>
          )}

          <div />
        </div>

        {agentError && <div className="agent-error">{agentError}</div>}

        <form
          className="agent-input-area"
          onSubmit={(event) => {
            event.preventDefault();
            handleAgentSend();
          }}
        >
          <textarea
            value={agentInput}
            onChange={(event) => setAgentInput(event.target.value)}
            placeholder="输入你的数据分析问题……"
            maxLength={2000}
            rows={3}
            disabled={agentSending || agentActionLoading}
          />

          <div className="agent-input-footer">
            <span>{agentInput.length}/2000</span>
            <button
              type="submit"
              disabled={
                !agentInput.trim() || agentSending || agentActionLoading
              }
            >
              {agentSending ? "处理中..." : "发送问题"}
            </button>
          </div>
        </form>
      </div>

      {/* 右侧任务执行区域 */}
      <aside className="agent-task-panel">
        <h3>任务执行详情</h3>

        {!agentTask ? (
          <div className="agent-task-empty">
            <span>◷</span>
            <p>提交问题后，这里将展示任务状态和执行结果。</p>
          </div>
        ) : (
          <>
            <div className="agent-task-meta">
              <div>
                <span>任务状态</span>
                <strong>{agentTask.status}</strong>
              </div>
              <div>
                <span>任务类型</span>
                <strong>{agentTask.task_type || "--"}</strong>
              </div>
              <div>
                <span>任务 ID</span>
                <small>{agentTask.task_id}</small>
              </div>
            </div>

            <div className="agent-task-section">
              <h4>工作流执行步骤</h4>

              {WORKFLOW_STEPS.map((step) => {
                const status = agentTask.steps?.[step.key] || "pending";

                return (
                  <div className="agent-step" key={step.key}>
                    <span className={`agent-step-dot ${status}`} />
                    <span>{step.label}</span>
                    <small>{status}</small>
                  </div>
                );
              })}
            </div>

            {agentTask.status === "awaiting_approval" && (
              <div className="agent-approval">
                <h4>SQL 待审批</h4>
                <pre>{agentTask.sql || "暂无 SQL 内容"}</pre>
                <div className="agent-approval-actions">
                  <button
                    onClick={() => handleAgentDecision("approve")}
                    disabled={agentActionLoading}
                  >
                    {agentActionLoading ? "处理中..." : "批准执行"}
                  </button>
                  <button
                    onClick={() => handleAgentDecision("reject")}
                    disabled={agentActionLoading}
                  >
                    拒绝
                  </button>
                </div>
              </div>
            )}

            {agentTask.error && (
              <div className="agent-task-error">
                <h4>执行错误</h4>
                <p>{agentTask.error}</p>
              </div>
            )}

            {agentTask.report && (
              <div className="agent-task-section">
                <h4>分析报告</h4>
                <pre className="agent-result">
                  {typeof agentTask.report === "string"
                    ? agentTask.report
                    : JSON.stringify(agentTask.report, null, 2)}
                </pre>
              </div>
            )}

            {agentTask.query_results?.length > 0 && (
              <div className="agent-task-section">
                <h4>查询结果</h4>
                <pre className="agent-result">
                  {JSON.stringify(agentTask.query_results, null, 2)}
                </pre>
              </div>
            )}
          </>
        )}
      </aside>
    </div>
  );
}

export default AgentsPage;
