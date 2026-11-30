"""数据采集统一入口（决策层）。

分层位置：
    collector  无状态，只认「时间范围」，负责鉴权 + 分页 + 重试
    api_client 本文件，负责「这次该拉哪个窗口」——水位线在这里参与决策
    main.run_etl  负责「拉完之后落库，全部成功再推进水位线」

增量逻辑：
    1. 无水位线（首次运行）→ 全量初始化，mode=full
    2. 有水位线 → 起点 = 水位线 - 回看窗口（默认 1 天），mode=incremental
       回看是为了让 T+1 的退款/结算变更能被重新拉到，配合 ODS/DWD 的
       upsert 幂等，重复拉取不会产生重复行
    3. 调用方显式传 start_time → mode=manual，用于人工补数与对账

水位线为什么不在这里推进：
    fetch 成功 ≠ 数据入库成功。如果在采集后就推进，一旦 DWD 写入失败，
    下次的窗口起点会越过这批数据，造成永久丢数。所以推进权交给 main。
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from config import (
    DATA_SOURCE,
    MOCK_API_HOST,
    MOCK_API_PORT,
    COLLECT_INCREMENTAL,
    COLLECT_LOOKBACK_DAYS,
    COLLECT_INITIAL_DAYS,
)
from src.etl.collector import get_collector
from src.etl.watermark import get_watermark, platform_key

logger = logging.getLogger(__name__)

TIME_FMT = "%Y-%m-%d %H:%M:%S"


@dataclass
class FetchResult:
    """一次采集的结果与窗口元信息，供 ETL 落库后决定是否推进水位线。"""

    orders: list = field(default_factory=list)
    mode: str = "full"                      # full / incremental / manual
    window_start: datetime = None           # 本次实际请求的起点（含回看补偿）
    window_end: datetime = None             # 本次实际请求的终点
    watermark_before: datetime = None       # 本次开始前的水位线
    max_business_time: datetime = None      # 本次拉到数据里的最大提交时间
    platform: str = None

    @property
    def next_watermark(self):
        """可推进到的水位线：取「已有水位线」与「本次最大业务时间」的较大者。

        没有拉到新数据时返回旧水位线，保证不会后退。
        """
        candidates = [t for t in (self.watermark_before, self.max_business_time) if t]
        return max(candidates) if candidates else None


def _parse_time(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.strptime(str(value)[:19], TIME_FMT)
    except ValueError:
        return None


def _max_submit_time(orders):
    """取订单里最大的「提交时间」。

    数据源统一返回 YYYY-MM-DD HH:MM:SS，字典序即时间序；解析失败的行直接跳过。
    """
    times = [t for t in (_parse_time(o.get("提交时间")) for o in orders) if t]
    return max(times) if times else None


def fetch_incremental(platform=None, start_time=None, end_time=None,
                      source=None, use_watermark=True):
    """按水位线算出窗口并采集，返回 FetchResult（不做任何持久化/推进）。"""
    source = source or DATA_SOURCE
    base_url = f"http://{MOCK_API_HOST}:{MOCK_API_PORT}"

    window_end = (_parse_time(end_time) or datetime.now()).replace(microsecond=0)

    # 总是读一次当前水位线：只用于「不后退」保护。
    # 手动补历史数据时本次最大业务时间可能小于现有水位线，
    # 若直接拿去推进就会把水位线拉回去，导致下次重复拉大量历史数据。
    watermark_before = get_watermark(source, platform)

    if start_time:
        mode = "manual"
        window_start = _parse_time(start_time)
    elif use_watermark and COLLECT_INCREMENTAL:
        if watermark_before:
            mode = "incremental"
            window_start = watermark_before - timedelta(days=COLLECT_LOOKBACK_DAYS)
        else:
            mode = "full"
            window_start = (
                window_end - timedelta(days=COLLECT_INITIAL_DAYS)
                if COLLECT_INITIAL_DAYS > 0 else None
            )
    else:
        mode = "full"
        window_start = (
            window_end - timedelta(days=COLLECT_INITIAL_DAYS)
            if COLLECT_INITIAL_DAYS > 0 else None
        )

    logger.info(
        "采集模式：%s | 数据源：%s | 平台：%s | 窗口：%s ~ %s",
        mode, source, platform or "全部",
        window_start.strftime(TIME_FMT) if window_start else "不限",
        window_end.strftime(TIME_FMT),
    )

    collector = get_collector(data_source=source, base_url=base_url)
    orders = collector.fetch_orders(
        platform=platform,
        start_time=window_start.strftime(TIME_FMT) if window_start else None,
        end_time=window_end.strftime(TIME_FMT),
    )

    result = FetchResult(
        orders=orders,
        mode=mode,
        window_start=window_start,
        window_end=window_end,
        watermark_before=watermark_before,
        max_business_time=_max_submit_time(orders),
        platform=platform_key(platform),
    )
    logger.info(
        "采集结果：%s 条 | 本次最大业务时间：%s | 水位线可推进至：%s",
        len(orders),
        result.max_business_time or "无",
        result.next_watermark or "无",
    )
    return result


def fetch_data(platform=None, start_time=None, end_time=None, incremental=True):
    """兼容旧调用：只返回订单列表。新代码请用 fetch_incremental() 拿到窗口信息。"""
    return fetch_incremental(
        platform=platform,
        start_time=start_time,
        end_time=end_time,
        use_watermark=incremental,
    ).orders
