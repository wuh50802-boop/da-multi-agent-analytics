
import json
import logging
import math
import re

import jieba

from ..storage.workflow_storage import get_conversation_workflow_history
from ..storage.conversation_storage import get_conversation_history

# jieba 首次加载词典会往日志里刷 DEBUG 行，压掉避免污染业务日志
logging.getLogger("jieba").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


def estimate_tokens(text):
    """粗估 Token 数（中文约 1.5 token/字，英文约 1.3 token/词）。

    不引入额外依赖，用于上下文裁剪的预算控制。
    精度要求不高——只要能稳定防止上下文超长即可。
    """
    if not text:
        return 0

    chinese = re.findall(r"[\u4e00-\u9fff]", text)
    words = re.findall(r"[a-zA-Z0-9_]+", text)
    others = re.findall(r"[^\u4e00-\u9fff\s]", text)

    return int(
        len(chinese) * 1.5
        + len(words) * 1.3
        + len(others) * 0.5
    )


def inject_knowledge(context, knowledge_hits):
    """把 RAG 检索命中的业务口径注入统一上下文。

    放在 task_history 之后、截断之前，确保 limiter 能按优先级裁剪。
    """
    if not knowledge_hits:
        return context

    blocks = []
    for index, hit in enumerate(knowledge_hits, start=1):
        blocks.append({
            "index": index,
            "title": hit.get("title", ""),
            "content": hit.get("content", ""),
            "score": hit.get("score"),
            "source": hit.get("source"),
        })

    context["knowledge"] = blocks
    context.setdefault("metadata", {})["selected_knowledge"] = len(blocks)

    logger.info(
        "业务口径已注入上下文 | Task：%s | 命中：%s",
        context.get("current_task", {}).get("task_id"),
        len(blocks)
    )
    return context


def format_knowledge_hits(knowledge_hits):
    """把 RAG 命中片段格式化为可直接拼入 Prompt 的文本块。

    全项目唯一的业务口径格式化实现，上下文与 SQL Agent 共用，
    避免两份实现漂移。
    """
    if not knowledge_hits:
        return ""

    lines = [
        "",
        "# Business Context（业务口径，来自企业知识库）",
        "以下口径为权威定义，与通用规则冲突时以本节为准：",
    ]

    for index, item in enumerate(knowledge_hits, start=1):
        lines.append(
            f"[{index}]《{item.get('title', '')}》："
            f"{item.get('content', '')}"
        )

    return "\n".join(lines) + "\n"


def format_knowledge_block(context):
    """把上下文中的知识片段格式化为可直接拼入 Prompt 的文本。"""
    return format_knowledge_hits(context.get("knowledge") or [])


def format_dialogue_brief(context, max_messages=6):
    """把最近对话压缩成简短文本，供规划/澄清类 Agent 理解指代与省略。

    只做截断与角色标注，不调用模型，避免额外成本。
    """
    messages = context.get("messages") or []
    if not messages:
        return ""

    keep = max(1, max_messages)
    recent = messages[-keep:]

    lines = [
        "# 最近对话（仅用于理解指代与省略，不代表当前任务的执行结果）"
    ]

    for message in recent:
        role = "用户" if message.get("role") == "user" else "助手"
        text = " ".join((message.get("content") or "").split())
        if len(text) > 120:
            text = text[:120] + "…"
        lines.append(f"{role}：{text}")

    return "\n".join(lines)


def compose_agent_input(question, context):
    """把问题与上下文中的最近对话、业务口径拼成 Agent 输入文本。

    规划与澄清两个 Agent 共用，保证输入结构一致。
    """
    if not context:
        return question

    parts = [question]

    brief = format_dialogue_brief(context)
    if brief:
        parts.append(brief)

    knowledge = format_knowledge_block(context).strip()
    if knowledge:
        parts.append(knowledge)

    return "\n\n".join(parts)


def _digest_assistant(content, max_chars):
    """把 AI 长回复压成摘要。

    对话上下文的作用是「理解指代与延续话题」，不是复述数据。
    上一轮的具体数字由 SQL 重新查，留在上下文里的 1000 字报告
    只会挤掉用户真正说的话。
    """
    text = " ".join((content or "").split())
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "…（后续内容已省略，具体数据需重新查询）"


def retrieve_recent_messages(
    conversation_id,
    exclude_task_id=None,
    limit=20,
    assistant_max_chars=200
):
    """
    获取当前会话最近的原始对话消息。

    只读取历史消息，排除当前任务，避免当前问题重复进入上下文。
    assistant 消息会被压成摘要（默认 200 字），防止长报告吃满 token 预算。
    """

    if not conversation_id:
        return []

    try:
        messages = get_conversation_history(
            conversation_id=conversation_id,
            exclude_task_id=exclude_task_id
        )

        messages = messages or []

        # 保留最近的消息
        if limit is not None:
            messages = messages[-limit:]

        original_chars = sum(len(m.get("content") or "") for m in messages)

        digested = []
        for message in messages:
            item = {
                "role": message.get("role"),
                "content": message.get("content") or "",
            }
            if item["role"] == "assistant" and assistant_max_chars > 0:
                item["content"] = _digest_assistant(
                    item["content"], assistant_max_chars
                )
                item["digested"] = True
            digested.append(item)

        kept_chars = sum(len(m["content"]) for m in digested)

        logger.info(
            "原始对话检索完成 | Conversation：%s | 数量：%s | 字数：%s -> %s",
            conversation_id,
            len(digested),
            original_chars,
            kept_chars,
        )

        return digested

    except Exception:
        logger.exception(
            "原始对话检索失败 | Conversation：%s",
            conversation_id
        )
        raise


def retrieve_recent_tasks(
    conversation_id,
    exclude_task_id=None,
    limit=10
):
    """
    获取当前会话最近的历史任务。
    """

    if not conversation_id:
        logger.warning("无法获取历史任务：conversation_id 为空")
        return []

    try:
        tasks = get_conversation_workflow_history(
            conversation_id=conversation_id,
            exclude_task_id=exclude_task_id,
            limit=limit
        )

        logger.info(
            "历史任务检索完成 | Conversation：%s | 数量：%s",
            conversation_id,
            len(tasks)
        )

        return tasks or []

    except Exception:
        logger.exception(
            "历史任务检索失败 | Conversation：%s",
            conversation_id
        )
        raise


def build_task_summaries(tasks):
    """
    将历史工作流任务提炼为简洁摘要。
    """

    summaries = []

    for task in tasks:
        summary = {
            "task_id": task.get("task_id"),
            "question": task.get("question"),
            "resolved_question": task.get("resolved_question"),
            "task_type": task.get("task_type"),
            "status": task.get("status"),
            "error": task.get("error")
        }

        result = task.get("query_results")

        if isinstance(result, list):
            summary["result_count"] = len(result)

        summaries.append(summary)

    logger.info(
        "历史任务摘要构建完成 | 原始任务数：%s | 摘要数：%s",
        len(tasks),
        len(summaries)
    )

    return summaries


# 只保留真正无信息量的虚词与提问脚手架。
# 业务词（平台、GMV、退款、抖店）绝不能进这张表——它们的区分度交给 IDF 自动稀释，
# 一旦写死丢弃，「只看抖店」这类追问就再也匹配不到带「抖店」的历史。
_CONTEXT_STOPWORDS = {
    "哪些", "哪个", "什么", "怎么", "如何", "是否", "可以", "帮我",
    "查询", "查一下", "一下", "还有", "多少", "统计", "分析", "看看",
    "请", "给", "以及", "并且", "每个", "分别", "情况", "数据",
    "问题", "区别", "最近", "目前", "现在", "进行", "需要",
    "的", "了", "和", "与", "或", "是", "在", "有", "按", "看",
    "把", "被", "呢", "吗", "啊", "那", "这", "这个", "那个", "它",
}


def _task_question(task):
    """历史任务用于匹配的问题文本：优先改写后的独立问题"""

    return (task.get("resolved_question") or task.get("question") or "").strip()


def _normalize_question(text):
    """归一化问题文本，用于「同题折叠」与「同题重试」判定

    去掉标点、空白并转小写，避免同一句话因标点差异被当成两个问题。
    """

    if not text:
        return ""

    return re.sub(r"[\s\W_]+", "", str(text).lower())


def _tokenize(text):
    """分词：中文走 jieba，英文/数字整体保留，过滤停用词与单字

    旧版把中文切成两字窗口，会产生「是什」「才的」这类跨词噪声；
    jieba 按词切分后再用 IDF 加权，才能区分「平台」和「退款率」的含金量。
    """

    if not text:
        return set()

    tokens = set()

    for word in jieba.lcut(str(text).lower()):
        word = word.strip()

        if not word or word in _CONTEXT_STOPWORDS:
            continue

        if re.fullmatch(r"[a-z0-9_]+", word):
            if len(word) >= 2:
                tokens.add(word)
        elif re.fullmatch(r"[\u4e00-\u9fff]+", word) and len(word) >= 2:
            tokens.add(word)

    return tokens


def _idf(document_frequency, total_docs):
    """平滑 IDF：几乎每个任务都含有的词（如「平台」）权重趋近 1，
    只出现在个别任务里的词（如「抖店」）权重更高。
    """

    return math.log((total_docs + 1) / (document_frequency + 1)) + 1.0


def select_context_tasks(
    current_question,
    summaries,
    max_tasks=5,
    recent_tasks=3
):
    """根据当前问题挑选要带给模型的历史任务。

    三条规则叠加，解决旧版「两字滑窗 + 正则兜底」的三个硬伤：

    1. **最近 recent_tasks 条无条件带上**。
       追问（「那它呢」「只看抖店」）往往一个业务关键词都不重复，
       靠关键词永远匹配不到；正则维护一张「那/呢/它」表也必然会漏。
       历史摘要本身很小（每条几十字），多带三条的成本远低于丢上下文的代价。
    2. **关键词用 jieba 分词 + IDF 加权**，不再切两字窗口。
       旧版把「GMV 和净GMV 的区别」匹配到了「刚才的问题是什么」，
       命中的是「是什」——这类噪声词 IDF 低，权重自然被压下去；
       「退款率」「抖店」这类只出现在少数任务里的词权重高。
    3. **同题折叠 + 同题重试置顶**。
       同一问题重试会产生多条摘要，全带上纯属浪费预算，只留最新一条；
       而问题原样重发（典型是拒绝/失败后重试）必须让它优先入选。

    返回按时间正序（旧 → 新），便于模型按叙事顺序理解。
    """

    if not current_question or not summaries:
        return []

    budget = max(0, min(max_tasks, len(summaries)))

    if budget == 0:
        return []

    # 1. 同题折叠：从新往旧扫，同一问题只留最新的一条
    seen_keys = set()
    candidates = []

    for index in range(len(summaries) - 1, -1, -1):
        question_key = _normalize_question(_task_question(summaries[index]))

        if question_key:
            if question_key in seen_keys:
                continue
            seen_keys.add(question_key)

        candidates.append(index)

    candidates.reverse()

    # 2. 分词与 IDF：只出现在少数任务里的词才是强信号
    current_tokens = _tokenize(current_question)
    token_map = {index: _tokenize(_task_question(summaries[index])) for index in candidates}

    document_frequency = {}

    for tokens in token_map.values():
        for token in tokens:
            document_frequency[token] = document_frequency.get(token, 0) + 1

    total_docs = max(1, len(candidates))

    keyword_scores = {}

    for index in candidates:
        matched = current_tokens & token_map[index]

        if not matched:
            continue

        keyword_scores[index] = sum(
            _idf(document_frequency.get(token, 1), total_docs)
            for token in matched
        )

    # 3. 同题重试：问题原样重发时优先保留最新那条同题任务
    current_key = _normalize_question(current_question)
    retry_index = None

    if current_key:
        for index in candidates:
            if _normalize_question(_task_question(summaries[index])) == current_key:
                retry_index = index

    selected = {}

    def take(index, reason):
        if index in selected or len(selected) >= budget:
            return
        selected[index] = reason

    if retry_index is not None:
        take(retry_index, "retry")

    # 注意：recent_tasks=0 时不能写 candidates[-0:]，那会退化成整段候选
    for index in (candidates[-recent_tasks:] if recent_tasks > 0 else []):
        take(index, "recent")

    for index, _score in sorted(
        keyword_scores.items(),
        key=lambda item: (item[1], item[0]),
        reverse=True
    ):
        take(index, "keyword")

    # 4. 按时间正序输出
    selected_tasks = []

    for index in sorted(selected):
        task = summaries[index]

        selected_tasks.append({
            "task_id": task.get("task_id"),
            "question": task.get("question"),
            "resolved_question": task.get("resolved_question"),
            "task_type": task.get("task_type"),
            "status": task.get("status"),
            "error": task.get("error"),
            "result_count": task.get("result_count"),
            "selection_reason": selected[index],
        })

    reasons = {}

    for reason in selected.values():
        reasons[reason] = reasons.get(reason, 0) + 1

    logger.info(
        "历史任务筛选完成 | 候选：%s | 折叠后：%s | 入选：%s | 来源：%s",
        len(summaries),
        len(candidates),
        len(selected_tasks),
        reasons
    )

    return selected_tasks


def build_agent_context(
    task_id,
    conversation_id,
    current_question,
    task_type=None
):
    """
    构建统一 Agent 上下文。

    messages：原始对话消息。
    task_history：筛选后的历史任务。
    """

    # 1. 获取原始对话
    messages = retrieve_recent_messages(
        conversation_id=conversation_id,
        exclude_task_id=task_id,
        limit=20
    )

    # 2. 获取历史任务
    tasks = retrieve_recent_tasks(
        conversation_id=conversation_id,
        exclude_task_id=task_id,
        limit=10
    )

    # 3. 构建历史任务摘要
    summaries = build_task_summaries(tasks)

    # 4. 筛选相关历史任务
    selected_tasks = select_context_tasks(
        current_question=current_question,
        summaries=summaries,
        max_tasks=5
    )

    # 5. 组装统一上下文
    context = {
        "current_task": {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "question": current_question,
            "task_type": task_type
        },
        "messages": messages,
        "task_history": selected_tasks,
        "knowledge": [],
        "metadata": {
            "total_messages": len(messages),
            "selected_messages": len(messages),
            "total_history": len(tasks),
            "selected_tasks": len(selected_tasks),
            "selected_knowledge": 0
        }
    }

    logger.info(
        "Agent 上下文构建完成 | Task：%s | 消息：%s | 历史任务：%s",
        task_id,
        len(messages),
        len(selected_tasks)
    )

    return context


def limit_context_size(
    context,
    max_messages=20,
    max_history=5,
    max_chars=4000,
    max_tokens=3000
):
    """
    限制上下文长度。

    裁剪优先级（从高到低）：
      1. 当前任务（必须保留）
      2. 业务口径知识 knowledge（RAG 命中，SQL 生成强依赖）
      3. 最近对话消息
      4. 相关历史任务摘要

    同时受 max_chars 与 max_tokens 双重约束，任一超限即停止追加。
    """

    current_task = context.get("current_task", {})
    messages = context.get("messages", [])
    task_history = context.get("task_history", [])
    knowledge = context.get("knowledge", [])

    limited_context = {
        "current_task": current_task,
        "messages": [],
        "task_history": [],
        "knowledge": [],
        "metadata": context.get("metadata", {}).copy()
    }

    def serialized(data):
        return json.dumps(data, ensure_ascii=False, default=str)

    def get_context_size(data):
        return len(serialized(data))

    def get_context_tokens(data):
        return estimate_tokens(serialized(data))

    def over_limit():
        return (
            get_context_size(limited_context) > max_chars
            or get_context_tokens(limited_context) > max_tokens
        )

    def update_metadata():
        meta = limited_context["metadata"]
        meta["selected_messages"] = len(limited_context["messages"])
        meta["selected_tasks"] = len(limited_context["task_history"])
        meta["selected_knowledge"] = len(limited_context["knowledge"])
        meta["context_truncated"] = (
            len(limited_context["messages"]) < len(messages)
            or len(limited_context["task_history"]) < len(task_history)
            or len(limited_context["knowledge"]) < len(knowledge)
        )
        meta["estimated_tokens"] = get_context_tokens(limited_context)
        meta["token_limit_exceeded"] = (
            get_context_tokens(limited_context) > max_tokens
        )

    # 1. 当前任务必须保留；超限则只保留任务本身
    if over_limit():
        limited_context["metadata"]["selected_messages"] = 0
        limited_context["metadata"]["selected_tasks"] = 0
        limited_context["metadata"]["selected_knowledge"] = 0
        limited_context["metadata"]["context_truncated"] = True
        limited_context["metadata"]["token_limit_exceeded"] = True
        logger.warning("当前任务上下文已超过限制")
        return limited_context

    # 2. 业务口径优先于对话与历史任务
    for item in knowledge:
        limited_context["knowledge"].append(item)
        if over_limit():
            limited_context["knowledge"].pop()
            break

    # 3. 保留最近的原始对话（max_messages<=0 表示不带对话）
    # 注意：不能写 messages[-max_messages:]，max_messages=0 时 -0 会退化成 messages[0:] 取全部
    recent_messages = messages[-max_messages:] if max_messages > 0 else []

    for message in reversed(recent_messages):
        limited_context["messages"].insert(0, message)
        if over_limit():
            limited_context["messages"].pop(0)
            break

    # 4. 最后追加相关历史任务
    # task_history 已按时间正序排列，超限时保留最新的若干条（追问靠的就是最近这些）
    candidates = (
        task_history[-max_history:] if max_history > 0 else []
    )

    for task in candidates:
        limited_context["task_history"].append(task)
        if over_limit():
            limited_context["task_history"].pop()
            break

    update_metadata()

    logger.info(
        "Agent 上下文长度控制完成 | 消息：%s | 历史任务：%s | 口径：%s | 估算 Token：%s",
        len(limited_context["messages"]),
        len(limited_context["task_history"]),
        len(limited_context["knowledge"]),
        limited_context["metadata"].get("estimated_tokens")
    )

    return limited_context
