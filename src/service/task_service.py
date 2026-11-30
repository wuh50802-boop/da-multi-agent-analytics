
import json
import logging

from src.core.workflow import (
    run_workflow,
    resume_workflow,
    continue_approved_workflow
)

from src.core.state import create_initial_state

from src.service.conversation_manager import (
    create_conversation,
    add_user_message
)

from src.storage.conversation_storage import conversation_exists

from src.storage.workflow_storage import (
    claim_task_approval,
    load_workflow_state,
    create_retry_task_atomically
)
logger = logging.getLogger(__name__)

# 等待审批时写进对话的 SQL 摘要长度
SQL_PREVIEW_CHARS = 300


def record_assistant_reply(result):
    """把任务终态回写到对话，供下一轮理解「上一轮到底发生了什么」。

    为什么不能只回写 completed：
    等待审批、执行失败、被拒绝这三类轮次如果不在对话里留痕，
    用户下一句「刚才为什么失败 / 换个写法」就会完全失去上下文，
    模型只能靠历史任务摘要里的 error 字段，而那份摘要还可能被关键词筛掉。

    返回写入的内容，未写入时返回 None。
    """
    conversation_id = result.get("conversation_id")
    task_id = result.get("task_id")

    if not conversation_id or not task_id:
        return None

    status = result.get("status")
    report = result.get("report")

    if status == "awaiting_approval":
        sql = (result.get("sql") or "").strip()
        if len(sql) > SQL_PREVIEW_CHARS:
            sql = sql[:SQL_PREVIEW_CHARS] + " …（完整 SQL 见任务详情）"
        content = "已生成 SQL，等待你审批后执行：\n" + sql

    elif status == "completed":
        if isinstance(report, str) and report.strip():
            content = report
        elif result.get("query_results") is not None:
            content = json.dumps(
                result["query_results"], ensure_ascii=False, default=str
            )
        else:
            content = "任务已完成，但没有返回可展示的结果。"

    elif status == "failed":
        content = f"任务执行失败：{result.get('error') or '未提供错误信息'}"

    elif status == "rejected":
        # 主动拒绝时 error 为空，需要与治理层拒绝区分开
        if result.get("error"):
            content = f"任务已被拒绝：{result['error']}"
        else:
            content = "你拒绝了这条 SQL，任务未执行。可以换个问法重新提问。"

    elif status == "budget_exceeded":
        content = (
            "任务超出预算限制已中止："
            f"{result.get('error') or '请缩小问题范围后重试'}"
        )

    elif status == "execution_lost":
        content = "任务执行权被其他执行者接管，本次执行已中止，请重试。"

    else:
        return None

    from src.service.conversation_manager import add_assistant_message

    add_assistant_message(conversation_id, task_id, content)
    return content


def create_task(
    question,
    conversation_id=None,
    trace_id=None,
    user=None,
    skip_entry_guard=False,
):
    """创建任务并启动工作流，不处理人工审批。

    入口治理：默认执行敏感词拦截并生成 traceId。
    """

    # 0. 入口治理：traceId + 敏感词拦截
    from src.governance.audit import new_trace_id
    from src.governance.entry import guard_entry

    trace_id = trace_id or new_trace_id()

    if not skip_entry_guard:
        passed, _risk, reason = guard_entry(
            question, trace_id=trace_id, task_id=None, actor=user or "user"
        )
        if not passed:
            return {
                "task_id": None,
                "status": "rejected",
                "error": reason,
                "trace_id": trace_id,
            }

    # 1. 没有传入对话 ID，就创建新对话
    if conversation_id is None:
        conversation_id = create_conversation()

    elif not conversation_exists(conversation_id):
        raise ValueError(
            f"对话不存在：{conversation_id}"
        )
    # 2. 创建工作流初始状态
    state = create_initial_state(
        question,
        conversation_id=conversation_id
    )
    state["trace_id"] = trace_id
    state["user"] = user

    logger.info(
        "创建工作流任务 | Task：%s | Conversation：%s",
        state["task_id"],
        conversation_id
    )

    # 3. 保存用户问题
    add_user_message(
        conversation_id,
        state["task_id"],
        question
    )

    # 4. 启动工作流
    result = run_workflow(state)

    # 5. 终态回写对话：等待审批 / 完成 / 失败 都要留痕
    record_assistant_reply(result)

    return result

def approve_task(task_id):
    """批准 SQL 并恢复工作流"""

    # 1. 原子领取审批权
    state = claim_task_approval(task_id, approved=True)

    if state is None:
        raise ValueError(f"未找到任务：{task_id}")

    if state is False:
        raise ValueError("当前任务已处理或不在等待审批状态，无法重复审批")

    # 2. 恢复工作流
    result = continue_approved_workflow(task_id)

    # 3. 终态回写对话（完成 / 失败 / 预算超限）
    record_assistant_reply(result)

    return result


def reject_task(task_id):
    """拒绝 SQL 并终止任务"""

    # 原子领取拒绝操作
    state = claim_task_approval(task_id, approved=False)

    if state is None:
        raise ValueError(f"未找到任务：{task_id}")

    if state is False:
        raise ValueError("当前任务已处理或不在等待审批状态，无法重复拒绝")

    # 拒绝也要在对话里留痕，否则下一轮追问「为什么不执行」会断片
    record_assistant_reply(state)

    return state

def resume_task(task_id):
    """
    恢复执行失败的任务
    """

    logger.info("收到任务恢复请求：%s", task_id)

    result = resume_workflow(task_id)

    record_assistant_reply(result)

    return result


def retry_task(task_id):
    """
    重新尝试被拒绝的任务。

    使用原始问题创建新任务，不修改原任务状态，
    并通过数据库行锁防止并发重复创建。
    """

    logger.info("收到任务重新尝试请求：%s", task_id)

    # 1. 读取原任务，获取问题和对话 ID
    original_state = load_workflow_state(task_id)

    if original_state is None:
        raise ValueError(f"未找到任务：{task_id}")

    if original_state["status"] != "rejected":
        raise ValueError(
            f"当前任务状态不允许重新尝试：{original_state['status']}"
        )

    question = original_state["question"]
    conversation_id = original_state.get("conversation_id")

    if not conversation_id:
        raise ValueError("原任务缺少 conversation_id，无法重新尝试")

    # 2. 创建一个全新的 State
    new_state = create_initial_state(
        question,
        conversation_id=conversation_id
    )

    # 3. 原子创建任务
    # 如果另一个请求已经创建过，就返回之前创建的任务
    result_state, created = create_retry_task_atomically(
        task_id,
        new_state
    )

    # 4. 只有真正创建新任务的请求才启动工作流
    if not created:
        logger.info(
            "检测到重复 retry 请求，不重复启动工作流 | Task：%s",
            result_state["task_id"]
        )
        return result_state

    # 5. 事务已经提交，释放数据库锁后再启动工作流
    result = run_workflow(result_state)

    record_assistant_reply(result)

    return result
