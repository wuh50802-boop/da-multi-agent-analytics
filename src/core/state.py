
from uuid import uuid4



def create_initial_state(question, conversation_id=None):
    """创建工作流初始状态"""

    return {
        "sql_approved": False,
        "task_id": str(uuid4()),
        "question": question,
        "resolved_question": None,
        "task_type": None,
        "reason": None,
        "routing_result": None,

        # 保存 Supervisor 的完整路由结果
        "routing_result": None,

        "sql": None,
        "query_results": None,
        "report": None,
        "conversation_id": conversation_id,
        "qa_result": None,

        # QA 返工闭环：质检次数、历史记录、当前重写意见
        "qa_attempts": 0,
        "qa_history": [],
        "revision_notes": None,

        # 企业治理：链路追踪 ID、分析规划、用户身份
        "trace_id": None,
        "analysis_plan": None,
        "user": None,

        # RAG 业务口径检索结果
        "knowledge": None,

        # 统一 Agent 上下文：一次构建、多步骤共享（规划/澄清/对话）
        "agent_context": None,

        "steps": {
            "routing": "pending",
            "knowledge_retrieval": "pending",
            "sql_generation": "pending",
            "sql_execution": "pending",
            "report_generation": "pending",
            "qa_review": "pending",
            "chat_response": "pending"
        },

        "status": "pending",
        "error": None
    }
