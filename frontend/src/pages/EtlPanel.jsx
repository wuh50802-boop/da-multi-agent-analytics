/**
 * 数据接入 ETL 面板：分层行数 + 运行历史 + 手动触发。
 * 纯展示组件，数据与回调由 GovernancePage 传入。
 */
function EtlPanel({ data, loading, running, note, error, onRefresh, onRun }) {
  const scheduler = data?.scheduler || {};
  const lastRun = scheduler.last_run;

  const lastRunText = lastRun
    ? `${
        lastRun.status === "success"
          ? "成功"
          : lastRun.status === "skipped"
            ? "跳过"
            : "失败"
      } ${(lastRun.finished_at || "").slice(11)}`
    : "本进程内尚未执行";

  return (
    <div className="gov-panel">
      <div className="gov-toolbar">
        <div className="gov-toolbar-stats">
          <span>
            调度
            <strong>{scheduler.schedule || "—"}</strong>
          </span>
          <span>
            下次运行
            <strong>{(scheduler.job?.next_run_time || "").slice(5) || "—"}</strong>
          </span>
          <span>
            上次运行
            <strong>{lastRunText}</strong>
          </span>
          <span>
            总行数
            <strong>{data ? Number(data.total_rows).toLocaleString() : "—"}</strong>
          </span>
        </div>
        <div className="gov-btn-group">
          <button
            type="button"
            className="filter-button"
            onClick={onRefresh}
            disabled={loading || running}
          >
            刷新
          </button>
          <button
            type="button"
            className="filter-button primary"
            onClick={onRun}
            disabled={running}
          >
            {running ? "执行中…" : "立即执行 ETL"}
          </button>
        </div>
      </div>

      {note && <div className="gov-note">{note}</div>}
      {error && <div className="error-message">{error}</div>}

      {loading && !data ? (
        <div className="page-placeholder">
          <p>正在统计数仓分层行数…</p>
        </div>
      ) : !data ? (
        <div className="page-placeholder">
          <h2>暂无 ETL 数据</h2>
          <p>点击「刷新」重新统计，或先执行一次 ETL。</p>
        </div>
      ) : (
        <>
          <div className="gov-layer-cards">
            {data.layers.map((layer) => {
              const latest = layer.tables
                .map((t) => t.freshness)
                .filter(Boolean)
                .sort()
                .pop();
              return (
                <div className="gov-layer-card" key={layer.key}>
                  <div className="gov-layer-label">{layer.label}</div>
                  <div className="gov-layer-rows">
                    {Number(layer.rows).toLocaleString()}
                    <em>行</em>
                  </div>
                  <div className="gov-layer-meta">
                    {layer.table_count} 张表 · {layer.desc}
                  </div>
                  <div className="gov-layer-fresh">
                    {latest ? `最新 ${latest}` : "无业务时间字段"}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="gov-card">
            <h3>分层明细</h3>
            <div className="task-table-wrapper">
              <table className="task-table">
                <thead>
                  <tr>
                    <th>层</th>
                    <th>表名</th>
                    <th>行数</th>
                    <th>最新业务时间</th>
                  </tr>
                </thead>
                <tbody>
                  {data.layers.flatMap((layer) =>
                    layer.tables.map((t) => (
                      <tr key={t.table}>
                        <td className="gov-nowrap">{layer.label}</td>
                        <td className="gov-mono">{t.table}</td>
                        <td>
                          {t.rows === null
                            ? "统计失败"
                            : Number(t.rows).toLocaleString()}
                        </td>
                        <td className="gov-nowrap">{t.freshness || "—"}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="gov-card">
            <h3>增量水位线</h3>
            {!data.watermarks || data.watermarks.length === 0 ? (
              <p className="gov-card-hint">
                还没有同步记录。首次运行会全量初始化，之后只拉水位线之后的新增与变更。
              </p>
            ) : (
              <div className="task-table-wrapper">
                <table className="task-table">
                  <thead>
                    <tr>
                      <th>数据源</th>
                      <th>平台</th>
                      <th>已同步至</th>
                      <th>上次采集窗口</th>
                      <th>上次条数</th>
                      <th>同步时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.watermarks.map((w) => (
                      <tr key={`${w.source}-${w.platform}`}>
                        <td className="gov-mono">{w.source}</td>
                        <td>{w.platform === "ALL" ? "全部平台" : w.platform}</td>
                        <td className="gov-nowrap">{w.last_sync_time || "—"}</td>
                        <td className="gov-nowrap">
                          {(w.last_window_start || "不限").slice(0, 16)} ~{" "}
                          {(w.last_window_end || "至今").slice(5, 16)}
                        </td>
                        <td>{w.last_fetched_rows ?? "—"}</td>
                        <td className="gov-nowrap">{w.last_run_at || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="gov-card-hint">
              每次采集从「已同步至」向前回退 1 天开始，补偿 T+1 才出现的退款与结算变更；
              窗口重叠部分靠唯一键幂等覆盖，不会产生重复行。
            </p>
          </div>

          <div className="gov-card">
            <h3>最近运行</h3>
            {data.recent_runs.length === 0 ? (
              <p className="gov-card-hint">
                还没有运行记录。点击「立即执行 ETL」，或等待每天 02:00 的定时任务。
              </p>
            ) : (
              <div className="task-table-wrapper">
                <table className="task-table">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>触发方式</th>
                      <th>操作方</th>
                      <th>结果</th>
                      <th>耗时</th>
                      <th>采集</th>
                      <th>ODS 总行数 → DWD</th>
                      <th>元数据</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.recent_runs.map((run, index) => (
                      <tr key={`${run.time}-${index}`}>
                        <td className="gov-nowrap">{run.time}</td>
                        <td>{run.action}</td>
                        <td>{run.actor}</td>
                        <td>
                          <span
                            className={
                              run.status === "success"
                                ? "gov-tag-ok"
                                : run.status === "failed"
                                  ? "gov-tag-danger"
                                  : "gov-tag-muted"
                            }
                          >
                            {run.status === "success"
                              ? "成功"
                              : run.status === "failed"
                                ? "失败"
                                : run.status}
                          </span>
                          {run.error && (
                            <div className="gov-detail-text">{run.error}</div>
                          )}
                        </td>
                        <td className="gov-nowrap">
                          {run.elapsed_seconds ?? "—"}s
                        </td>
                        <td className="gov-nowrap">
                          {run.collect_mode === "incremental"
                            ? `增量 ${run.fetched_rows ?? "—"} 条`
                            : run.collect_mode === "full"
                              ? `全量 ${run.fetched_rows ?? "—"} 条`
                              : "—"}
                        </td>
                        <td className="gov-nowrap">
                          {run.ods_rows ?? "—"} → {run.dwd_rows ?? "—"}
                        </td>
                        <td className="gov-nowrap">{run.metadata_fields ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="gov-card-hint">
              立即执行会重跑 ODS → DWD → DIM → DWS → ADS，并在末尾同步元数据字典；
              同一时刻只允许一次 ETL，手动与定时共用同一把锁。
            </p>
          </div>
        </>
      )}
    </div>
  );
}

export default EtlPanel;
