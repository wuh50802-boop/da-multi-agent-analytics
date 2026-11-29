"""LangChain tool calling 适配层。

用 ChatOpenAI 指向 DeepSeek（OpenAI 兼容端点），bind_tools 后
让模型自主选择只读工具，执行工具调用循环，最终收敛为文本回答。

关键约束（对齐方案 B）：
- 只绑定 READ_ONLY 工具，执行类工具不暴露，人工审批门禁不受影响
- 每轮调用前检查预算，沿用 llm_client 的 check_task_budget
- Token 用量写入同一张 llm_usage_logs，agent_name 标记为 tool_agent
- 工具调用结果写审计，保证可追溯
"""

import logging

from langchain_openai import ChatOpenAI
from langchain_core.messages import (
    HumanMessage, SystemMessage, ToolMessage,
)

from config import DEEPSEEK_API_KEY
from src.core.budget import check_task_budget, BudgetExceededError
from src.storage.usage_storage import save_usage_log
from src.governance.audit import write_audit
from src.tools.registry import get_tools

logger = logging.getLogger(__name__)

MODEL_NAME = "deepseek-flash"

# Prompt 不再预置表结构，模型需「列表 → 查表结构 → 查口径 → 出 SQL」，
# 轮次上限相应放宽；超出后由 _force_final_answer 强制收敛。
MAX_TOOL_ROUNDS = 6

# 轮次耗尽时的收敛指令：强制模型停止调工具、直接产出 SQL
FORCE_FINAL_INSTRUCTION = (
    "以上为工具检索过程。现在停止调用工具，"
    "基于已获取的信息直接输出最终 SQL："
    "只输出一条 SELECT 语句，不要解释，不要 markdown 代码块。"
)


def get_chat_model(bind_tools_enabled=True):
    """构造 DeepSeek ChatOpenAI 实例。

    bind_tools_enabled=False 时返回不绑定工具的裸模型，
    用于轮次耗尽后的强制收敛（此时模型必须直接产出答案）。
    """
    if not DEEPSEEK_API_KEY:
        raise ValueError("未配置 DEEPSEEK_API_KEY，请检查 .env 文件")

    llm = ChatOpenAI(
        model=MODEL_NAME,
        api_key=DEEPSEEK_API_KEY,
        base_url="https://api.deepseek.com",
        temperature=0,
    )
    if not bind_tools_enabled:
        return llm
    return llm.bind_tools(get_tools(stage="pre_approval"))


def _record_usage(response, task_id):
    """把单次模型调用的 token 用量写入 llm_usage_logs。"""
    usage = response.usage_metadata or {}
    prompt_tokens = usage.get("input_tokens", 0)
    completion_tokens = usage.get("output_tokens", 0)
    save_usage_log(
        task_id=task_id,
        agent_name="tool_agent",
        model_name=MODEL_NAME,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )


def _force_final_answer(messages, task_id=None):
    """轮次耗尽兜底：换不绑工具的模型，强制输出最终 SQL。

    不能直接返回一句"轮次已达上限"——那句话会被当成 SQL 送进
    validate_sql，导致整条问数链路失败。
    """
    if task_id is not None and not check_task_budget(task_id):
        raise BudgetExceededError(
            f"任务 {task_id} 已超过预算，停止 tool calling"
        )

    model = get_chat_model(bind_tools_enabled=False)
    response = model.invoke(
        list(messages) + [HumanMessage(content=FORCE_FINAL_INSTRUCTION)]
    )
    _record_usage(response, task_id)
    return response.content or ""


def chat_with_tools(
    question,
    system_prompt,
    task_id=None,
    trace_id=None,
    max_rounds=MAX_TOOL_ROUNDS,
):
    """运行 tool calling 循环，返回模型最终文本回答。

    流程：
      用户问题 -> 模型（可请求工具）-> 执行只读工具 -> 结果回灌 ->
      模型继续 -> ... -> 无工具请求时输出最终文本。
    """
    model = get_chat_model()
    tool_map = {t.name: t for t in get_tools(stage="pre_approval")}

    messages = []
    if system_prompt:
        messages.append(SystemMessage(content=system_prompt))
    messages.append(HumanMessage(content=question))

    final_answer = ""

    for round_index in range(1, max_rounds + 1):
        if task_id is not None and not check_task_budget(task_id):
            raise BudgetExceededError(
                f"任务 {task_id} 已超过预算，停止 tool calling"
            )

        response = model.invoke(messages)
        _record_usage(response, task_id)

        tool_calls = response.tool_calls or []
        messages.append(response)

        if not tool_calls:
            final_answer = response.content or ""
            break

        for call in tool_calls:
            name = call.get("name")
            args = call.get("args", {})
            call_id = call.get("id")

            tool = tool_map.get(name)
            if tool is None:
                result = f"未知工具：{name}"
            else:
                try:
                    result = tool.invoke(args)
                except Exception as exc:
                    result = f"工具执行失败：{exc}"

            # 审计存头部 + 尾部而非一次性截断：
            # 表结构类返回较长，字段按 DDL 顺序排，只留头部会让
            # 后加的字段（如新增列）在审计里"消失"，无法回溯模型看到什么。
            result_text = str(result)
            write_audit(
                "execution", f"Tool calling：{name}",
                task_id=task_id, trace_id=trace_id,
                actor="tool_agent",
                detail={
                    "tool": name,
                    "args": args,
                    "result_chars": len(result_text),
                    "result_head": result_text[:400],
                    "result_tail": result_text[-200:],
                },
                risk_level="L1",
            )
            logger.info("工具调用完成：%s | 轮次：%s", name, round_index)

            messages.append(
                ToolMessage(content=str(result), tool_call_id=call_id)
            )
    else:
        logger.warning(
            "tool calling 达到最大轮次（%s），转入无工具强制收敛", max_rounds
        )
        final_answer = _force_final_answer(messages, task_id=task_id)

    return final_answer
