
import logging

from src.llm_client import chat_with_deepseek
from src.prompts.sql_generator import SQL_GENERATOR_SYSTEM_PROMPT
from src.governance.metadata import get_schema_context
from src.core.context_manager import format_knowledge_hits
from config import ALLOWED_TABLES, ENABLE_TOOL_CALLING

logger = logging.getLogger(__name__)


def generate_sql(question, task_id=None, knowledge=None, use_tools=None,
                 trace_id=None):
    """根据用户问题生成 SQL。

    优先使用元数据字典中的真实表结构（治理驱动），
    字典未采集时回退到静态提示词。
    knowledge 为 RAG 检索命中的业务口径片段，注入后模型须优先遵守。
    trace_id 用于把 tool calling 的工具调用写入同一条链路审计。
    """

    system_prompt = SQL_GENERATOR_SYSTEM_PROMPT

    dynamic_schema = get_schema_context(ALLOWED_TABLES)
    if dynamic_schema:
        # 用动态 Schema 替换静态提示词中的可用数据表段落
        marker_start = system_prompt.find("可用数据表：")
        marker_end = system_prompt.find("# Metric Rules")
        if marker_start != -1 and marker_end != -1:
            system_prompt = (
                system_prompt[:marker_start]
                + dynamic_schema + "\n"
                + system_prompt[marker_end:]
            )
            logger.info("SQL 提示词已注入元数据字典 Schema")

    # RAG 业务口径注入：命中片段作为权威口径，优先级高于通用规则
    # 格式化统一由 context_manager 提供，避免与上下文链路出现两份实现
    if knowledge:
        system_prompt += format_knowledge_hits(knowledge)
        logger.info("SQL 提示词已注入 %s 条业务口径", len(knowledge))

    # SQL 生成统一走 tool calling 主链路：模型可自主调用只读工具补充信息
    # （表结构、业务口径、可用表清单），工具只读、不触碰人工审批门禁。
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

    # 降级路径：仅当 ENABLE_TOOL_CALLING=false 时启用，用于工具链路故障回退
    messages = [{"role": "user", "content": question}]

    sql = chat_with_deepseek(
        messages,
        system_prompt=system_prompt,
        agent_name="sql_agent",
        task_id=task_id
    )

    logger.info("SQL 生成成功（原生降级模式）")
    return sql
