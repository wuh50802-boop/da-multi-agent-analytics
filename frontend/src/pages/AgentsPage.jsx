import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../api";
import { API_BASE_URL } from "../api";
import { WORKFLOW_STEPS } from "../constants";

// 会话列表上的任务状态标记
const CONVERSATION_STATUS = {
  awaiting_approval: { label: "待审批", cls: "warn" },
  failed: { label: "失败", cls: "error" },
  rejected: { label: "已拒绝", cls: "error" },
  completed: { label: "完成", cls: "ok" },
};

// 会话时间：当天只显示时分，跨天显示月/日
function formatConversationTime(value) {
  if (!value) return "";

  const date = new Date(String(value).replace(" ", "T"));

  if (Number.isNaN(date.getTime())) return "";

  const now = new Date();
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");

  if (date.toDateString() === now.toDateString()) {
    return `${hh}:${mm}`;
  }

  return `${date.getMonth() + 1}/${date.getDate()}`;
}

// 把库里的消息还原成界面消息结构
function mapStoredMessages(messages, tasks) {
  let lastQuestion = "";

  return (messages || []).map((message) => {
    if (message.role === "user") {
      lastQuestion = message.content;

      return {
        id: `db-${message.id}`,
        role: "user",
        content: message.content,
      };
    }

    return {
      id: `db-${message.id}`,
      role: "assistant",
      content: message.content,
      taskId: message.task_id,
      question: lastQuestion,
      resolvedQuestion: tasks?.[message.task_id]?.resolved_question || undefined,
    };
  });
}

/**
 * Agent 分析页：左侧会话列表、中间对话、右侧任务执行详情。
 * 该页常驻挂载以保留会话内容，切走时由父级隐藏。
 */
function AgentsPage({ active }) {
  // Agent 对话状态
  const [agentInput, setAgentInput] = useState("");
  const [agentMessages, setAgentMessages] = useState([]);
  const [agentConversationId, setAgentConversationId] = useState(null);
  const [agentTask, setAgentTask] = useState(null);
  const [agentSending, setAgentSending] = useState(false);
  const [agentActionLoading, setAgentActionLoading] = useState(false);
  const [agentError, setAgentError] = useState("");

  // 历史会话
  const [conversations, setConversations] = useState([]);
  const [conversationTotal, setConversationTotal] = useState(0);
  const [conversationsLoading, setConversationsLoading] = useState(false);
  const [conversationLoading, setConversationLoading] = useState(false);

  // 拉取会话列表
  const loadConversations = useCallback(async () => {
    setConversationsLoading(true);

    try {
      const data = await apiRequest(
        `${API_BASE_URL}/conversations?limit=100`,
        undefined,
        "获取会话列表失败",
      );

      setConversations(data.conversations || []);
      setConversationTotal(data.total || 0);
    } catch (err) {
      setAgentError(err.message);
    } finally {
      setConversationsLoading(false);
    }
  }, []);

  // 首次进入该页时才请求，避免首页加载被拖慢
  useEffect(() => {
    if (active) loadConversations();
  }, [active, loadConversations]);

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

  // 从库里重新拉整段会话（消息 + 任务状态）
  const reloadConversationMessages = async (conversationId) => {
    const data = await apiRequest(
      `${API_BASE_URL}/conversations/${conversationId}`,
      undefined,
      "刷新会话失败",
    );

    setAgentMessages(mapStoredMessages(data.messages, data.tasks));

    return data;
  };

  // 点击左侧会话：还原消息，并把右侧定位到最近一条任务
  const handleSelectConversation = async (conversationId) => {
    if (conversationLoading || agentSending || agentActionLoading) return;

    if (conversationId === agentConversationId) return;

    setConversationLoading(true);
    setAgentError("");

    try {
      const data = await reloadConversationMessages(conversationId);

      setAgentConversationId(conversationId);
      setAgentInput("");

      const lastTaskId = [...(data.messages || [])]
        .reverse()
        .find((message) => message.task_id)?.task_id;

      if (!lastTaskId) {
        setAgentTask(null);
        return;
      }

      try {
        const detail = await apiRequest(
          `${API_BASE_URL}/tasks/${lastTaskId}`,
          undefined,
          "加载任务详情失败",
        );

        setAgentTask(detail);
      } catch {
        // 任务记录被清理时不阻断会话还原
        setAgentTask(null);
      }
    } catch (err) {
      setAgentError(err.message);
    } finally {
      setConversationLoading(false);
    }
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
          question,
          // 多轮改写结果：让用户看到系统把追问补全成了什么
          resolvedQuestion: detail.resolved_question,
          content: buildAgentReply(detail),
        },
      ]);

      // 新会话或新轮次都要刷新列表
      loadConversations();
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

      // 审批会在库里追加一条结果消息，直接以库为准
      if (agentConversationId) {
        await reloadConversationMessages(agentConversationId);
        loadConversations();
      } else {
        setAgentMessages((prev) =>
          prev.map((message) =>
            message.taskId === detail.task_id
              ? {
                  ...message,
                  content: buildAgentReply(detail),
                  resolvedQuestion: detail.resolved_question,
                }
              : message,
          ),
        );
      }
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
      {/* 左侧历史会话 */}
      <aside className="agent-conv-panel">
        <div className="agent-conv-head">
          <h3>历史会话</h3>
          <span>{conversationTotal}</span>
        </div>

        <div className="agent-conv-list">
          {conversationsLoading && (
            <p className="agent-conv-hint">加载中…</p>
          )}

          {!conversationsLoading && conversations.length === 0 && (
            <p className="agent-conv-hint">暂无历史会话</p>
          )}

          {conversations.map((conversation) => {
            const status = CONVERSATION_STATUS[conversation.last_task_status];

            return (
              <div
                key={conversation.conversation_id}
                className={`agent-conv-item ${
                  conversation.conversation_id === agentConversationId
                    ? "active"
                    : ""
                }`}
                onClick={() =>
                  handleSelectConversation(conversation.conversation_id)
                }
                title={conversation.title}
              >
                <div className="agent-conv-title">{conversation.title}</div>
                <div className="agent-conv-meta">
                  <span>
                    {formatConversationTime(conversation.updated_at)} ·{" "}
                    {conversation.message_count} 条
                  </span>
                  {status && (
                    <span className={`agent-conv-badge ${status.cls}`}>
                      {status.label}
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </aside>

      {/* 中间对话区域 */}
      <div className="agent-chat-panel">
        <div className="agent-panel-header">
          <div>
            <h2>数据分析 Agent</h2>
            <p>
              {conversationLoading
                ? "正在还原历史会话…"
                : agentConversationId
                  ? "继续提问会沿用这段会话的上下文"
                  : "向多个智能体提问，完成数据分析任务"}
            </p>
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
                {message.role === "assistant" &&
                  message.resolvedQuestion &&
                  message.resolvedQuestion !== message.question && (
                    <div className="agent-message-resolved">
                      <span>理解为</span>
                      {message.resolvedQuestion}
                    </div>
                  )}
                <pre>{message.content}</pre>
              </div>
            </div>
          ))}

          {(agentSending || conversationLoading) && (
            <div className="agent-thinking">
              <span className="agent-loading-dot"></span>
              {agentSending
                ? "Agent 正在处理你的问题，请稍候……"
                : "正在加载会话消息……"}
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
