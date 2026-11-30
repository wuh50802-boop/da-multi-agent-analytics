"""ETL 运维服务：为前端提供「手动触发 + 分层行数 + 运行历史」。

设计要点：
1. 手动触发与定时触发共用同一把锁，避免两次 ETL 同时写同一批表。
2. 每次运行结果写审计（event_type=etl），前端历史来自审计表而非内存，
   服务重启后仍可回溯。
3. 行数统计只读 COUNT(*)，按分层组织，失败的表单独降级为空值，不阻断整体。
"""

import json
import logging
import threading
from datetime import datetime

from src.governance.audit import query_audit, write_audit

logger = logging.getLogger(__name__)

# 数仓分层：前端按这个顺序渲染，与 ETL 的数据流向一致
LAYERS = [
    {
        "key": "ods",
        "label": "ODS 原始层",
        "desc": "接口原始快照，保留 JSON 原文",
        "tables": ["ods_orders_raw"],
        "freshness_column": None,
    },
    {
        "key": "dwd",
        "label": "DWD 明细层",
        "desc": "清洗后的订单明细宽表",
        "tables": ["dwd_orders"],
        "freshness_column": "支付时间",
    },
    {
        "key": "dim",
        "label": "DIM 维度层",
        "desc": "商品与达人的累计画像",
        "tables": ["dim_product", "dim_kol"],
        "freshness_column": "最后成交时间",
    },
    {
        "key": "dws",
        "label": "DWS 汇总层",
        "desc": "达人 × 日期 × 平台的日汇总",
        "tables": ["dws_kol_daily"],
        "freshness_column": "统计日期",
    },
    {
        "key": "ads",
        "label": "ADS 应用层",
        "desc": "面向榜单场景的月度结果",
        "tables": ["ads_kol_rank"],
        "freshness_column": "统计月份",
    },
]

# 允许统计的表白名单，避免任何拼接风险
_ALLOWED_TABLES = {t for layer in LAYERS for t in layer["tables"]}

# ETL 互斥锁：手动与定时共用
_etl_lock = threading.Lock()


class EtlBusyError(RuntimeError):
    """已有 ETL 正在执行。"""


def _table_stats(table, freshness_column=None):
    """统计单表行数与最新业务时间；失败时返回 rows=None 而不抛出。"""
    import mysql.connector
    from config import DB_CONFIG

    if table not in _ALLOWED_TABLES:
        return {"table": table, "rows": None, "freshness": None, "error": "表不在白名单"}

    conn = None
    cursor = None
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()
        cursor.execute(f"SELECT COUNT(*) FROM `{table}`")
        rows = cursor.fetchone()[0]

        freshness = None
        if freshness_column:
            cursor.execute(
                f"SELECT MAX(`{freshness_column}`) FROM `{table}`"
            )
            value = cursor.fetchone()[0]
            if isinstance(value, datetime):
                freshness = value.strftime("%Y-%m-%d %H:%M:%S")
            elif value is not None:
                freshness = str(value)

        return {"table": table, "rows": rows, "freshness": freshness, "error": None}
    except Exception as e:
        logger.warning("统计表 %s 行数失败：%s", table, e)
        return {"table": table, "rows": None, "freshness": None, "error": "统计失败"}
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


def get_table_overview():
    """按分层返回各表行数与最新业务时间。"""
    layers = []
    total_rows = 0
    for layer in LAYERS:
        tables = [
            _table_stats(t, layer["freshness_column"]) for t in layer["tables"]
        ]
        layer_rows = sum(t["rows"] or 0 for t in tables)
        total_rows += layer_rows
        layers.append({
            "key": layer["key"],
            "label": layer["label"],
            "desc": layer["desc"],
            "table_count": len(tables),
            "rows": layer_rows,
            "tables": tables,
        })
    return {"layers": layers, "total_rows": total_rows}


def get_recent_runs(limit=10):
    """从审计日志读取最近 ETL 运行记录（手动 + 定时）。"""
    rows = query_audit(event_type="etl", limit=limit)
    runs = []
    for row in rows:
        detail = row.get("detail")
        if isinstance(detail, str):
            try:
                detail = json.loads(detail)
            except json.JSONDecodeError:
                detail = {}
        detail = detail or {}
        runs.append({
            "time": row.get("created_at"),
            "actor": row.get("actor"),
            "action": row.get("action"),
            "status": detail.get("status", "unknown"),
            "elapsed_seconds": detail.get("elapsed_seconds"),
            "collect_mode": detail.get("collect_mode"),
            "fetched_rows": detail.get("fetched_rows"),
            "window_start": detail.get("window_start"),
            "window_end": detail.get("window_end"),
            "watermark": detail.get("watermark"),
            "ods_rows": detail.get("ods_rows"),
            "dwd_rows": detail.get("dwd_rows"),
            "metadata_fields": detail.get("metadata_fields"),
            "error": detail.get("error"),
        })
    return runs


def get_etl_overview():
    """前端一次拿全：分层行数 + 最近运行 + 调度状态 + 增量水位线。"""
    from src.service.scheduler import get_scheduler_status
    from src.etl.watermark import get_all_watermarks

    overview = get_table_overview()
    overview["recent_runs"] = get_recent_runs()
    overview["scheduler"] = get_scheduler_status()
    overview["watermarks"] = get_all_watermarks()
    return overview


def run_etl_guarded(source="manual", actor="admin"):
    """执行一次 ETL，失败抛异常；同一时刻只允许一个实例。

    source：manual（前端点击）/ scheduled（定时任务），写入审计便于区分。
    """
    if not _etl_lock.acquire(blocking=False):
        raise EtlBusyError("已有 ETL 正在执行，请等待本次完成")

    started_at = datetime.now()
    action = "ETL 手动执行" if source == "manual" else "ETL 定时执行"
    try:
        from main import run_etl

        stats = run_etl()
        write_audit(
            "etl",
            action,
            actor=actor,
            detail={
                "status": "success",
                "source": source,
                "elapsed_seconds": stats.get("elapsed_seconds"),
                "collect_mode": stats.get("collect_mode"),
                "window_start": stats.get("window_start"),
                "window_end": stats.get("window_end"),
                "fetched_rows": stats.get("fetched_rows"),
                "watermark": stats.get("watermark"),
                "ods_rows": stats.get("ods_rows"),
                "dwd_rows": stats.get("dwd_rows"),
                "metadata_fields": stats.get("metadata_fields"),
                "metadata_error": stats.get("metadata_error"),
                "error": None,
            },
            risk_level="L2",
        )
        return stats
    except Exception as e:
        write_audit(
            "etl",
            action,
            actor=actor,
            detail={
                "status": "failed",
                "source": source,
                "elapsed_seconds": round(
                    (datetime.now() - started_at).total_seconds(), 2
                ),
                "error": str(e),
            },
            risk_level="L3",
        )
        logger.exception("ETL 执行失败（source=%s）", source)
        raise
    finally:
        _etl_lock.release()
