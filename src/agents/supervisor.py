import json
import logging
import re

from src.llm_client import chat_with_deepseek
from src.prompts.supervisor import SUPERVISOR_SYSTEM_PROMPT

logger = logging.getLogger(__name__)

VALID_TASK_TYPES = {"sql", "analysis", "chat", "clarification", "reject"}

# 格式纠错提示：只在第一次解析失败后追加
FORMAT_RETRY_HINT = (
    "上一次输出无法解析为约定的 JSON 对象（可能被包成了数组、加了代码块或说明文字）。"
    "请重新输出：只输出一个 JSON 对象，不要数组、不要代码块、不要任何解释。"
    "字段为 task_type、reason、resolved_question。"
    "字段内容里不要使用任何引号；若必须引用原话，请用中文书名号「」。"
)


def _strip_code_fence(text):
    """去掉 ```json ... ``` 包裹。"""

    text = text.strip()

    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)

    return text.strip()


def _escape_inner_quotes(text):
    """修复字符串内部未转义的双引号。

    模型写 reason 时常输出： "reason": "用户说"那它呢"，指代不明"
    中文里习惯用双引号强调，一落到 JSON 里就把字符串提前闭合了。

    判定规则：字符串内的 `"` 若后面紧跟 `,` `}` `]` 或结尾，才是合法闭合；
    否则视为内容引号，补上反斜杠。中文标点（，：）不会被误判成分隔符。
    """

    out = []
    index = 0
    length = len(text)
    in_string = False

    while index < length:
        char = text[index]

        if in_string and char == "\\" and index + 1 < length:
            out.append(text[index:index + 2])
            index += 2
            continue

        if char != '"':
            out.append(char)
            index += 1
            continue

        if not in_string:
            in_string = True
            out.append(char)
            index += 1
            continue

        lookahead = index + 1
        while lookahead < length and text[lookahead] in " \t\r\n":
            lookahead += 1

        following = text[lookahead] if lookahead < length else ""

        if following in (",", "}", "]", ":"):
            in_string = False
            out.append(char)
        else:
            out.append('\\"')

        index += 1

    return "".join(out)


def _loads_lenient(text):
    """依次尝试：原样 → 修引号 → 去尾随逗号。全失败才抛错。"""

    repaired = _escape_inner_quotes(text)

    candidates = [text]
    if repaired != text:
        candidates.append(repaired)
    candidates.append(re.sub(r",\s*([}\]])", r"\1", repaired))

    last_error = None

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except ValueError as exc:
            last_error = exc

    raise last_error


def _parse_routing_response(response):
    """解析路由模型返回，兼容常见的格式漂移。

    对话越长，模型越容易把结果包成数组、把字段写成列表、
    在字符串里塞未转义的引号。这里统一收敛，
    避免一次格式漂移就让整个任务失败。
    """
    data = _loads_lenient(_strip_code_fence(response))

    # 模型偶尔返回 [{...}]，取出第一个对象
    if isinstance(data, list):
        data = data[0] if data else {}

    if not isinstance(data, dict):
        raise ValueError("模型返回结构不是 JSON 对象")

    task_type = data.get("task_type")
    if isinstance(task_type, list):
        task_type = task_type[0] if task_type else None
    if isinstance(task_type, str):
        task_type = task_type.strip().lower()

    if task_type not in VALID_TASK_TYPES:
        raise ValueError(f"模型返回了无效任务类型：{task_type}")

    resolved_question = data.get("resolved_question")
    if isinstance(resolved_question, list):
        resolved_question = " ".join(str(item) for item in resolved_question if item)
    if not isinstance(resolved_question, str) or not resolved_question.strip():
        raise ValueError("模型没有返回 resolved_question")

    reason = data.get("reason")
    if isinstance(reason, list):
        reason = "；".join(str(item) for item in reason if item)

    return {
        "task_type": task_type,
        "reason": reason,
        "resolved_question": resolved_question.strip(),
    }


def route_task(context, task_id=None):
    """
    根据统一上下文判断任务类型，
    并将当前问题转换为完整、独立的问题。

    输出格式异常时携带纠错提示重试一次：多轮对话里模型格式漂移的概率
    随上下文变长而上升，不能一次解析失败就让整个任务失败。
    """

    current_task = context.get("current_task", {})
    messages = context.get("messages", [])
    task_history = context.get("task_history", [])

    question = current_task.get("question")

    if not question:
        raise ValueError("统一上下文中缺少当前问题")

    # 1. 加入原始对话消息
    conversation_messages = list(messages)

    # 2. 整理筛选后的历史任务摘要
    if task_history:
        task_context = []

        for item in task_history:
            task_context.append({
                "task_id": item.get("task_id"),
                "question": item.get("question"),
                "resolved_question": item.get("resolved_question"),
                "task_type": item.get("task_type"),
                "status": item.get("status"),
                "error": item.get("error"),
                "result_count": item.get("result_count")
            })

        conversation_messages.append({
            "role": "system",
            "content": (
                "以下是当前对话中与用户问题相关的历史任务摘要。\n"
                "请结合历史任务理解用户的省略、代词和指代表达，"
                "但不要把历史任务当作当前任务。\n"
                "历史任务可能包含失败或未完成的任务，"
                "不能将其视为已经成功执行的数据结果。\n"
                "历史任务摘要：\n"
                + json.dumps(
                    task_context,
                    ensure_ascii=False,
                    default=str
                )
            )
        })

    # 3. 加入当前问题
    conversation_messages.append({
        "role": "user",
        "content": question
    })

    # 4. 调用模型并解析，格式异常时纠错重试一次
    last_error = None

    for attempt in (1, 2):
        response = chat_with_deepseek(
            conversation_messages,
            system_prompt=SUPERVISOR_SYSTEM_PROMPT,
            agent_name="supervisor",
            task_id=task_id,
            # 路由是分类任务，需要可复现：默认温度下同一条提问
            # 会在 sql / clarification 之间摆动，评测结果也就不可比。
            temperature=0
        )

        try:
            result = _parse_routing_response(response)

        except (json.JSONDecodeError, ValueError) as error:
            last_error = error
            logger.warning(
                "Supervisor 输出格式异常（第 %s 次）：%s | 原文：%s",
                attempt, error, (response or "")[:200]
            )

            if attempt == 1:
                conversation_messages.append({
                    "role": "assistant",
                    "content": response
                })
                conversation_messages.append({
                    "role": "user",
                    "content": FORMAT_RETRY_HINT
                })
            continue

        logger.info(
            "任务路由成功：%s | 完整问题：%s",
            result["task_type"],
            result["resolved_question"]
        )

        # 记录这是第几次调用才拿到合法输出：
        # 1 表示首轮就合规，2 表示靠格式纠错重试兜住。
        # workflow 只读取 task_type / reason / resolved_question，多这个键不影响状态。
        result["llm_attempts"] = attempt

        return result

    raise last_error
