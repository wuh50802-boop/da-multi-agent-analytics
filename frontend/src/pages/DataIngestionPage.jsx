import { useCallback, useEffect, useState } from "react";
import { API_BASE_URL, apiRequest } from "../api";
import EtlPanel from "./EtlPanel";

/**
 * 数据接入：数仓 ETL 运维页。
 * 与治理台平级，负责触发 ETL、展示分层行数与运行历史。
 * active 由父级传入，页面未激活时不发起请求；每次激活都会重新统计。
 */
function DataIngestionPage({ active }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/etl/overview`,
        null,
        "加载 ETL 概览失败"
      );
      setData(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  // 每次进入页面都重新统计，行数变化才能及时反映
  useEffect(() => {
    if (!active) return;
    loadOverview();
  }, [active, loadOverview]);

  const handleRun = async () => {
    setRunning(true);
    setNote("");
    setError("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/etl/run`,
        null,
        "触发 ETL 失败",
        {
          method: "POST",
          headers: { "X-User-Id": "data-ingestion-console" },
        }
      );
      const stats = res.stats || {};
      setNote(
        `ETL 完成：耗时 ${stats.elapsed_seconds}s，ODS ${stats.ods_rows} 行 → DWD ${stats.dwd_rows} 行，元数据 ${stats.metadata_fields} 字段`
      );
      await loadOverview();
    } catch (err) {
      setError(err.message);
    } finally {
      setRunning(false);
    }
  };

  return (
    <EtlPanel
      data={data}
      loading={loading}
      running={running}
      note={note}
      error={error}
      onRefresh={loadOverview}
      onRun={handleRun}
    />
  );
}

export default DataIngestionPage;
