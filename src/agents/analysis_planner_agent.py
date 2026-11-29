import json
import logging

from src.llm_client import chat_with_deepseek
from src.prompts.analysis_planner import ANALYSIS_PLANNER_SYSTEM_PROMPT
from src.core.context_manager import compose_agent_input

logger = logging.getLogger(__name__)


def plan_analysis(question, task_id=None, context=None):
    """分析规划 Agent：把用户问题拆成目标/指标/维度/策略的结构化计划。

    context 为统一 Agent 上下文；提供时带上最近对话与业务口径，
    让规划阶段就能感知指代与口径约束。
    """

    response = chat_with_deepseek(
        [{"role": "user", "content": compose_agent_input(question, context)}],
        system_prompt=ANALYSIS_PLANNER_SYSTEM_PROMPT,
        agent_name="analysis_planner_agent",
        task_id=task_id
    )

    try:
        plan = json.loads(response)
    except (json.JSONDecodeError, ValueError):
        logger.warning("分析计划解析失败，使用最小计划")
        plan = {
            "goal": question,
            "metrics": [],
            "dimensions": [],
            "strategy": "直接生成 SQL",
            "feasible": True,
            "note": "计划解析失败",
        }

    logger.info("分析规划完成：feasible=%s", plan.get("feasible"))
    return plan
