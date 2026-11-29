import logging

from src.llm_client import chat_with_deepseek
from src.prompts.sql_generator import SQL_GENERATOR_SYSTEM_PROMPT
from config import ENABLE_TOOL_CALLING

logger = logging.getLogger(__name__)


def generate_sql(question, task_id=None, use_tools=None, trace_id=None):
    """根据用户问题生成 SQL。

    Prompt 中不预置任何表结构与业务口径：模型在运行时通过只读工具
    （list_allowed_tables / get_table_schema / search_business_docs）
    动态获取，表结构变化或口径更新无需改动 Prompt。
    trace_id 用于把 tool calling 的工具调用写入同一条链路审计。
    """

    system_prompt = SQL_GENERATOR_SYSTEM_PROMPT

    # SQL 生成统一走 tool calling 主链路：模型可自主调用只读工具补充信息，
    # 工具只读、不触碰人工审批门禁。
    # ENABLE_TOOL_CALLING 不再是"模式开关"，而是链路异常时的可回滚降级开关。
    if use_tools is None:
        use_tools = ENABLE_TOOL_CALLING

    if use_tools:
        from src.tools.langchain_adapter import chat_with_tools

        sql = chat_with_tools(
            question=question,
            system_prompt=system_prompt,
            task_id=task_id,
            trace_id=trace_id,
        )
        logger.info("SQL 生成成功（tool calling 主链路）")
        return sql

    # 降级路径：仅当 ENABLE_TOOL_CALLING=false 时启用。
    # 此时 Prompt 里没有表结构，仅用于工具链路故障时观察行为，不保证 SQL 质量。
    messages = [{"role": "user", "content": question}]

    sql = chat_with_deepseek(
        messages,
        system_prompt=system_prompt,
        agent_name="sql_agent",
        task_id=task_id
    )

    logger.info("SQL 生成成功（原生降级模式）")
    return sql
