
import logging
import re

import mysql.connector
from config import (
    DB_CONFIG, 
    MAX_QUERY_ROWS,
    SQL_QUERY_TIMEOUT,
    ALLOWED_TABLES,
    AGENT_DB_CONFIG
    )

logger = logging.getLogger(__name__)


_SQL_BLOCK_PATTERN = re.compile(
    r"```(?:sql)?\s*(.+?)```", re.IGNORECASE | re.DOTALL
)


def extract_sql(text):
    """从模型回答中提取可执行的 SQL 语句。

    tool calling 模式下模型经过多轮工具调用后，倾向于返回
    "根据表结构，SQL 如下：```sql SELECT ...```" 这类带说明的文本；
    原生模式下 prompt 要求只输出 SQL。两种形态都要能兜住，
    否则说明文字会直接进 validate_sql 被拒绝。
    """
    if not text:
        return ""

    raw = str(text).strip()

    # 1) 优先取 markdown 代码块内的内容
    block = _SQL_BLOCK_PATTERN.search(raw)
    if block:
        raw = block.group(1).strip()

    # 2) 定位语句起点：CTE（WITH）必须在 SELECT 之前保留，
    #    否则 WITH x AS (...) SELECT 会被砍成从第一个 SELECT 开始，
    #    括号不配平，白名单校验也认不出 x 是 CTE 别名。
    with_match = re.search(
        r"\bWITH\s+`?[a-zA-Z_][a-zA-Z0-9_]*`?\s+AS\s*\(", raw, re.IGNORECASE
    )
    select_match = re.search(r"\bSELECT\b", raw, re.IGNORECASE)

    if with_match and (select_match is None or with_match.start() < select_match.start()):
        raw = raw[with_match.start():]
    elif select_match:
        raw = raw[select_match.start():]

    # 3) 按分号截断，只保留第一条语句（多条会被 validate_sql 判为违规）
    if ";" in raw:
        raw = raw.split(";", 1)[0]

    return raw.strip()


def validate_sql(sql):
    """检查 SQL 是否为允许执行的查询"""

    sql = extract_sql(sql)

    if not sql or not sql.strip():
        raise ValueError("SQL 不能为空")

    # 去掉首尾空白和末尾分号
    sql = sql.strip().rstrip(";").strip()

    # 只允许以 SELECT 开头；WITH 开头是合法 CTE，
    # 其主体若为写操作会被下面的 forbidden 正则抓到（如 WITH ... DELETE）
    if not re.match(r"^(SELECT|WITH)\b", sql, re.IGNORECASE):
        raise ValueError("只允许执行 SELECT 查询")

    # 禁止多条 SQL 拼接
    if ";" in sql:
        raise ValueError("不允许执行多条 SQL")

    # 禁止常见危险操作
    forbidden = re.compile(
        r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|"
        r"TRUNCATE|REPLACE|GRANT|REVOKE|CALL)\b",
        re.IGNORECASE
    )

    if forbidden.search(sql):
        raise ValueError("SQL 包含不允许的操作")
    
    # 检查 SQL 引用的表是否在白名单中
    table_pattern = re.compile(
        r"\b(?:FROM|JOIN)\s+`?([a-zA-Z_][a-zA-Z0-9_]*)`?",
        re.IGNORECASE
    )

    # CTE 别名不是物理表：WITH kol_gmv AS (...) 里的 kol_gmv
    # 会被 FROM 正则当成表名抓出来，导致合法查询被白名单拒掉。
    # 先把 CTE 名收集起来，校验时跳过。
    cte_pattern = re.compile(
        r"(?:\bWITH\b|,)\s*`?([a-zA-Z_][a-zA-Z0-9_]*)`?\s+AS\s*\(",
        re.IGNORECASE
    )
    cte_names = {m.group(1).lower() for m in cte_pattern.finditer(sql)}

    tables = table_pattern.findall(sql)

    if not tables:
        raise ValueError("SQL 中没有识别到查询表")

    for table in tables:
        if table.lower() in cte_names:
            continue
        if table.lower() not in [t.lower() for t in ALLOWED_TABLES]:
            raise ValueError(f"不允许查询数据表：{table}")

    return sql


def execute_sql(sql):
    """安全检查后执行 SQL 并返回查询结果"""

    connection = None
    cursor = None

    try:
        sql = validate_sql(sql)

        connection = mysql.connector.connect(**AGENT_DB_CONFIG)

        cursor = connection.cursor(dictionary=True)

        # 设置当前会话的查询执行时间上限
        cursor.execute(
            "SET SESSION MAX_EXECUTION_TIME = %s",
            (SQL_QUERY_TIMEOUT * 1000,)
        )

        # 查询并验证当前会话配置
        cursor.execute(
            "SELECT @@SESSION.max_execution_time AS timeout_ms"
        )

        timeout_result = cursor.fetchone()

        logger.info(
            "当前 MySQL 会话查询超时限制：%s 毫秒",
            timeout_result["timeout_ms"]
        )

        # 执行用户查询
        cursor.execute(sql)
        
        # 最多获取 MAX_QUERY_ROWS + 1 条，用来判断是否超出限制
        results = cursor.fetchmany(MAX_QUERY_ROWS + 1)

        if len(results) > MAX_QUERY_ROWS:
            raise ValueError(
                f"查询结果超过最大限制：{MAX_QUERY_ROWS} 条，"
                "请缩小查询范围"
            )

        logger.info("SQL 执行成功，返回 %s 条记录", len(results))

        return results

    except Exception:
        logger.exception("SQL 执行失败")
        raise

    finally:
        if cursor:
            cursor.close()

        if connection:
            connection.close()
