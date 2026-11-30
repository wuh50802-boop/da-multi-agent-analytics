"""增量同步水位线（watermark）读写。

分层职责：
    collector  无状态，只认「时间范围」，负责分页拉取
    api_client 决策层，用水位线算出「这次该拉哪个窗口」
    本模块     存储层，只做水位线的读 / 写，不参与任何采集决策

为什么存表而不是存文件：
    1. 与 ODS/DWD 同库，水位线推进可以跟在 ETL 落库成功之后判断；
    2. (source, platform) 唯一键天然防止并发任务互相覆盖；
    3. 便于「数据接入」页展示同步进度，也便于人工回滚水位线补数。

推进时机（关键约束）：
    只在 ETL 全流程成功之后由 main.run_etl 调用 save_watermark()。
    「采到了但没落库」的数据不能算已同步，否则水位线越过它就会永久丢数。
"""

import logging
from datetime import datetime

import mysql.connector

from config import DB_CONFIG

logger = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS `sys_sync_state` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
  `source` VARCHAR(32) NOT NULL COMMENT '数据源标识 mock_api/doudian',
  `platform` VARCHAR(32) NOT NULL DEFAULT 'ALL' COMMENT '平台维度，ALL 表示不分平台',
  `last_sync_time` DATETIME DEFAULT NULL COMMENT '水位线：已成功落库的最大业务时间',
  `last_window_start` DATETIME DEFAULT NULL COMMENT '上次采集窗口起点（含回看补偿）',
  `last_window_end` DATETIME DEFAULT NULL COMMENT '上次采集窗口终点',
  `last_fetched_rows` INT NOT NULL DEFAULT 0 COMMENT '上次窗口拉到条数',
  `last_run_at` DATETIME DEFAULT NULL COMMENT '上次成功同步时间',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_source_platform` (`source`, `platform`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统-增量同步水位线表'
"""

_table_checked = False


def _connect():
    return mysql.connector.connect(**DB_CONFIG)


def ensure_table():
    """惰性建表（幂等）。schema.sql 是权威定义，这里只是让首次运行不必手工执行 DDL。"""
    global _table_checked
    if _table_checked:
        return
    connection = None
    cursor = None
    try:
        connection = _connect()
        cursor = connection.cursor()
        cursor.execute(DDL)
        connection.commit()
        _table_checked = True
    except mysql.connector.Error:
        logger.warning("水位线表检查失败（将继续按无水位线全量采集）", exc_info=True)
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def platform_key(platform):
    """平台维度的水位线键：None 统一记为 ALL"""
    return platform or "ALL"


def get_watermark(source, platform=None):
    """读取水位线，返回 datetime；从未同步过则返回 None（表示要全量初始化）。"""
    ensure_table()
    connection = None
    cursor = None
    try:
        connection = _connect()
        cursor = connection.cursor()
        cursor.execute(
            "SELECT `last_sync_time` FROM sys_sync_state WHERE `source` = %s AND `platform` = %s",
            (source, platform_key(platform)),
        )
        row = cursor.fetchone()
        return row[0] if row and row[0] else None
    except mysql.connector.Error:
        logger.warning("读取水位线失败，本次按全量采集", exc_info=True)
        return None
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def save_watermark(source, platform, sync_time, window_start=None,
                   window_end=None, fetched_rows=0):
    """推进水位线（upsert）。sync_time 为空时不推进，避免把水位线写成 NULL。"""
    if not sync_time:
        return False
    ensure_table()
    connection = None
    cursor = None
    try:
        connection = _connect()
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO sys_sync_state
                (`source`, `platform`, `last_sync_time`, `last_window_start`,
                 `last_window_end`, `last_fetched_rows`, `last_run_at`)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                `last_sync_time` = VALUES(`last_sync_time`),
                `last_window_start` = VALUES(`last_window_start`),
                `last_window_end` = VALUES(`last_window_end`),
                `last_fetched_rows` = VALUES(`last_fetched_rows`),
                `last_run_at` = VALUES(`last_run_at`)
            """,
            (
                source,
                platform_key(platform),
                sync_time,
                window_start,
                window_end,
                fetched_rows,
                datetime.now(),
            ),
        )
        connection.commit()
        logger.info(
            "水位线推进：%s/%s -> %s（本次窗口 %s ~ %s，%s 条）",
            source, platform_key(platform), sync_time,
            window_start or "不限", window_end or "至今", fetched_rows,
        )
        return True
    except mysql.connector.Error:
        if connection:
            connection.rollback()
        logger.exception("水位线推进失败")
        return False
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()


def get_all_watermarks():
    """列出全部水位线，供前端「数据接入」页展示。"""
    ensure_table()
    connection = None
    cursor = None
    try:
        connection = _connect()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT `source`, `platform`, `last_sync_time`, `last_window_start`,
                   `last_window_end`, `last_fetched_rows`, `last_run_at`
            FROM sys_sync_state
            ORDER BY `updated_at` DESC
            """
        )
        rows = cursor.fetchall()
        for row in rows:
            for key in ("last_sync_time", "last_window_start", "last_window_end", "last_run_at"):
                if row.get(key):
                    row[key] = row[key].strftime("%Y-%m-%d %H:%M:%S")
        return rows
    except mysql.connector.Error:
        logger.warning("读取水位线列表失败", exc_info=True)
        return []
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
