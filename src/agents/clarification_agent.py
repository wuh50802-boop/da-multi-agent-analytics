import logging

from src.llm_client import chat_with_deepseek
from src.prompts.clarification import CLARIFICATION_SYSTEM_PROMPT
from src.core.context_manager import compose_agent_input

logger = logging.getLogger(__name__)


def ask_clarification(question, task_id=None, context=None):
    """澄清 Agent：问题信息不足时，说明缺口并给出补充示例。

    context 为统一 Agent 上下文；提供时能结合最近对话判断
    “这个/它”等指代究竟指向什么，避免答非所问。
    """

    answer = chat_with_deepseek(
        [{"role": "user", "content": compose_agent_input(question, context)}],
        system_prompt=CLARIFICATION_SYSTEM_PROMPT,
        agent_name="clarification_agent",
        task_id=task_id
    )

    logger.info("澄清回复生成完成")
    return answer
