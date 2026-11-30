
import logging
import mysql.connector

from config import DB_CONFIG

logger = logging.getLogger(__name__)


def save_message(conversation_id, task_id, role, content):
    """保存一条对话消息"""

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor()

        sql = """
            INSERT INTO conversation_messages (
                conversation_id,
                task_id,
                role,
                content
            )
            VALUES (%s, %s, %s, %s)
        """

        values = (
            conversation_id,
            task_id,
            role,
            content
        )

        cursor.execute(sql, values)
        connection.commit()

        logger.info(
            "对话消息保存成功 | Conversation：%s | Role：%s",
            conversation_id,
            role
        )

    except Exception:
        if connection:
            connection.rollback()

        logger.exception("对话消息保存失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()



def get_conversation_history(conversation_id, exclude_task_id=None):
    """读取对话历史，可排除指定任务的消息"""

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor(dictionary=True)

        sql = """
            SELECT role, content
            FROM conversation_messages
            WHERE conversation_id = %s
        """

        values = [conversation_id]

        # 排除当前任务，避免当前问题重复进入 LLM
        if exclude_task_id is not None:
            sql += " AND (task_id IS NULL OR task_id != %s)"
            values.append(exclude_task_id)

        sql += " ORDER BY id ASC"

        cursor.execute(sql, tuple(values))
        messages = cursor.fetchall()

        logger.info(
            "对话历史读取成功 | Conversation：%s | 消息数量：%s",
            conversation_id,
            len(messages)
        )

        return messages

    except Exception:
        logger.exception("读取对话历史失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()

def _build_title(text, max_length=30):
    """用首条提问生成会话标题：压平换行、超长截断"""

    if not text:
        return "未命名会话"

    title = " ".join(str(text).split())

    if len(title) <= max_length:
        return title

    return title[:max_length] + "…"


def list_conversations(limit=50, offset=0):
    """列出会话：按最后活跃时间倒序，带标题与条数"""

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor(dictionary=True)

        # 标题取首条用户消息，最后任务取最近一条带 task_id 的消息
        sql = """
            SELECT
                m.conversation_id,
                COUNT(*) AS message_count,
                MIN(m.created_at) AS created_at,
                MAX(m.created_at) AS updated_at,
                (
                    SELECT t.content
                    FROM conversation_messages t
                    WHERE t.conversation_id = m.conversation_id AND t.role = 'user'
                    ORDER BY t.id ASC
                    LIMIT 1
                ) AS first_question,
                (
                    SELECT t.task_id
                    FROM conversation_messages t
                    WHERE t.conversation_id = m.conversation_id AND t.task_id IS NOT NULL
                    ORDER BY t.id DESC
                    LIMIT 1
                ) AS last_task_id
            FROM conversation_messages m
            GROUP BY m.conversation_id
            ORDER BY updated_at DESC
            LIMIT %s OFFSET %s
        """

        cursor.execute(sql, (limit, offset))
        rows = cursor.fetchall() or []

        # 批量补齐最后任务的状态，避免列表里每行再查一次
        task_ids = [row["last_task_id"] for row in rows if row.get("last_task_id")]
        status_map = {}

        if task_ids:
            placeholders = ",".join(["%s"] * len(task_ids))
            cursor.execute(
                f"SELECT task_id, status FROM workflow_runs WHERE task_id IN ({placeholders})",
                tuple(task_ids),
            )

            status_map = {r["task_id"]: r["status"] for r in cursor.fetchall()}

        conversations = []

        for row in rows:
            conversations.append(
                {
                    "conversation_id": row["conversation_id"],
                    "title": _build_title(row.get("first_question")),
                    "message_count": row["message_count"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "last_task_id": row.get("last_task_id"),
                    "last_task_status": status_map.get(row.get("last_task_id")),
                }
            )

        return conversations

    except Exception:
        logger.exception("会话列表读取失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()


def count_conversations():
    """会话总数"""

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor()

        cursor.execute(
            "SELECT COUNT(DISTINCT conversation_id) FROM conversation_messages"
        )

        return cursor.fetchone()[0] or 0

    except Exception:
        logger.exception("会话总数统计失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()


def get_conversation_messages(conversation_id):
    """按时间正序读取整段会话（含任务 ID，用于还原审批态）"""

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT id, role, content, task_id, created_at
            FROM conversation_messages
            WHERE conversation_id = %s
            ORDER BY id ASC
            """,
            (conversation_id,),
        )

        return cursor.fetchall() or []

    except Exception:
        logger.exception("会话消息读取失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()


def get_conversation_tasks(conversation_id):
    """会话涉及的任务状态：前端据此还原「待审批」等状态"""

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                w.task_id,
                w.status,
                w.task_type,
                w.error,
                w.created_at,
                JSON_UNQUOTE(JSON_EXTRACT(w.state_json, '$.resolved_question')) AS resolved_question
            FROM workflow_runs w
            WHERE w.task_id IN (
                SELECT DISTINCT task_id
                FROM conversation_messages
                WHERE conversation_id = %s AND task_id IS NOT NULL
            )
            ORDER BY w.created_at ASC
            """,
            (conversation_id,),
        )

        return {row["task_id"]: row for row in cursor.fetchall()}

    except Exception:
        logger.exception("会话任务状态读取失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()


def conversation_exists(conversation_id):
    """检查对话是否存在"""

    connection = None
    cursor = None

    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        cursor = connection.cursor()

        sql = """
            SELECT 1
            FROM conversation_messages
            WHERE conversation_id = %s
            LIMIT 1
        """

        cursor.execute(sql, (conversation_id,))

        return cursor.fetchone() is not None

    except Exception:
        logger.exception("检查对话是否存在失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()