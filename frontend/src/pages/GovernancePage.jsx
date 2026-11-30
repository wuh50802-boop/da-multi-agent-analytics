import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API_BASE_URL, apiRequest } from "../api";
import EtlPanel from "./EtlPanel";

const TABS = [
  { key: "etl", label: "数据接入 ETL", desc: "数仓分层行数、手动触发与运行历史" },
  { key: "metadata", label: "元数据字典", desc: "表结构与字段含义的唯一权威来源" },
  { key: "knowledge", label: "知识库", desc: "业务口径文档，由 Agent 在生成 SQL 时按需检索" },
  { key: "audit", label: "审计日志", desc: "全链路留痕，按 trace_id 串联" },
];

const RAG_MODES = [
  { key: "hybrid", label: "混合检索（BM25 + 向量）" },
  { key: "bm25", label: "关键词检索（BM25）" },
  { key: "vector", label: "向量检索（语义）" },
];

function formatDetail(detail) {
  if (!detail) return "—";
  if (typeof detail === "string") return detail;
  const text = JSON.stringify(detail, null, 0);
  return text.length > 120 ? `${text.slice(0, 120)}…` : text;
}

/**
 * 治理台：元数据字典、知识库、审计日志。
 * active 由父级传入，页面未激活时不发起任何请求。
 */
function GovernancePage({ active }) {
  const [tab, setTab] = useState("etl");

  // ---------- 数据接入 ETL ----------
  const [etlData, setEtlData] = useState(null);
  const [etlLoading, setEtlLoading] = useState(false);
  const [etlError, setEtlError] = useState("");
  const [etlRunning, setEtlRunning] = useState(false);
  const [etlNote, setEtlNote] = useState("");

  const loadEtl = useCallback(async () => {
    setEtlLoading(true);
    setEtlError("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/etl/overview`,
        null,
        "加载 ETL 概览失败"
      );
      setEtlData(res);
    } catch (err) {
      setEtlError(err.message);
    } finally {
      setEtlLoading(false);
    }
  }, []);

  const handleRunEtl = async () => {
    setEtlRunning(true);
    setEtlNote("");
    setEtlError("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/etl/run`,
        null,
        "触发 ETL 失败",
        {
          method: "POST",
          headers: { "X-User-Id": "governance-console" },
        }
      );
      const stats = res.stats || {};
      setEtlNote(
        `ETL 完成：耗时 ${stats.elapsed_seconds}s，ODS ${stats.ods_rows} 行 → DWD ${stats.dwd_rows} 行，元数据 ${stats.metadata_fields} 字段`
      );
      await loadEtl();
      // ETL 末尾会重新同步元数据字典，已加载过字典时一并刷新
      if (metadata.length > 0) {
        await loadMetadata();
      }
    } catch (err) {
      setEtlError(err.message);
    } finally {
      setEtlRunning(false);
    }
  };

  // ---------- 元数据字典 ----------
  const [metadata, setMetadata] = useState([]);
  const [metadataLoading, setMetadataLoading] = useState(false);
  const [metadataError, setMetadataError] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [syncNote, setSyncNote] = useState("");
  const [selectedTable, setSelectedTable] = useState("");

  const loadMetadata = useCallback(async () => {
    setMetadataLoading(true);
    setMetadataError("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/metadata`,
        null,
        "加载元数据字典失败"
      );
      setMetadata(res.data || []);
    } catch (err) {
      setMetadataError(err.message);
    } finally {
      setMetadataLoading(false);
    }
  }, []);

  const handleSync = async () => {
    setSyncing(true);
    setSyncNote("");
    setMetadataError("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/metadata/sync`,
        null,
        "同步元数据失败",
        { method: "POST" }
      );
      setSyncNote(`同步完成，共采集 ${res.field_count} 个字段`);
      await loadMetadata();
    } catch (err) {
      setMetadataError(err.message);
    } finally {
      setSyncing(false);
    }
  };

  const tableGroups = useMemo(() => {
    const map = new Map();
    metadata.forEach((row) => {
      if (!map.has(row.table_name)) {
        map.set(row.table_name, {
          table: row.table_name,
          comment: row.table_comment || "",
          fields: [],
        });
      }
      map.get(row.table_name).fields.push(row);
    });
    return Array.from(map.values());
  }, [metadata]);

  useEffect(() => {
    if (!selectedTable && tableGroups.length > 0) {
      setSelectedTable(tableGroups[0].table);
    }
  }, [tableGroups, selectedTable]);

  const activeGroup = tableGroups.find((g) => g.table === selectedTable);
  const lastSyncedAt = metadata.reduce(
    (latest, row) => (row.updated_at > latest ? row.updated_at : latest),
    ""
  );

  // ---------- 知识库 ----------
  const [docs, setDocs] = useState([]);
  const [docsError, setDocsError] = useState("");
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadContent, setUploadContent] = useState("");
  const [uploadFile, setUploadFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadNote, setUploadNote] = useState("");
  const fileInputRef = useRef(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState("hybrid");
  const [searchHits, setSearchHits] = useState([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [rebuilding, setRebuilding] = useState(false);

  const loadDocs = useCallback(async () => {
    setDocsError("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/rag/documents`,
        null,
        "加载文档列表失败"
      );
      setDocs(res.data || []);
    } catch (err) {
      setDocsError(err.message);
    }
  }, []);

  // 选择文件：自动用文件名填充标题（标题已填则保留）
  const handleFilePick = (event) => {
    const file = event.target.files?.[0] || null;
    setUploadFile(file);
    setUploadNote("");

    if (file && !uploadTitle.trim()) {
      setUploadTitle(file.name.replace(/\.[^.]+$/, ""));
    }
  };

  // 上传 Word / 文本文件：交给后端解析后切块
  const handleFileUpload = async () => {
    if (!uploadFile) {
      setUploadNote("请先选择要上传的文件");
      return;
    }

    setUploading(true);
    setUploadNote("");

    try {
      const form = new FormData();
      form.append("file", uploadFile);
      form.append("title", uploadTitle.trim());

      const res = await apiRequest(
        `${API_BASE_URL}/admin/rag/documents/upload`,
        null,
        "上传文件失败",
        { method: "POST", body: form }
      );

      setUploadNote(
        `已解析并切分为 ${res.chunk_count} 块，向量模型 ${res.embedding_model}`
      );
      setUploadFile(null);
      setUploadTitle("");
      if (fileInputRef.current) fileInputRef.current.value = "";
      await loadDocs();
    } catch (err) {
      setUploadNote(err.message);
    } finally {
      setUploading(false);
    }
  };

  const handleUpload = async () => {
    if (!uploadTitle.trim() || !uploadContent.trim()) {
      setSearchError("");
      setUploadNote("标题和正文都不能为空");
      return;
    }
    setUploading(true);
    setUploadNote("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/rag/documents`,
        null,
        "上传文档失败",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: uploadTitle.trim(),
            content: uploadContent.trim(),
            source_type: "text",
          }),
        }
      );
      setUploadNote(
        `已入库并切分为 ${res.chunks ?? res.chunk_count ?? "若干"} 块，已写入向量库`
      );
      setUploadTitle("");
      setUploadContent("");
      await loadDocs();
    } catch (err) {
      setUploadNote(err.message);
    } finally {
      setUploading(false);
    }
  };

  const handleSearch = async () => {
    if (!searchQuery.trim()) {
      setSearchError("请输入检索内容");
      return;
    }
    setSearching(true);
    setSearchError("");
    setSearchHits([]);
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/rag/search`,
        null,
        "检索失败",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            query: searchQuery.trim(),
            top_k: 5,
            mode: searchMode,
          }),
        }
      );
      setSearchHits(res.data || []);
    } catch (err) {
      setSearchError(err.message);
    } finally {
      setSearching(false);
    }
  };

  const handleRebuild = async () => {
    setRebuilding(true);
    setUploadNote("");
    try {
      const res = await apiRequest(
        `${API_BASE_URL}/admin/rag/rebuild`,
        null,
        "重建向量库失败",
        { method: "POST" }
      );
      setUploadNote(`向量库已重建，共 ${res.chunks} 个片段`);
    } catch (err) {
      setUploadNote(err.message);
    } finally {
      setRebuilding(false);
    }
  };

  // ---------- 审计日志 ----------
  const [auditRows, setAuditRows] = useState([]);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState("");
  const [auditTraceId, setAuditTraceId] = useState("");
  const [auditTaskId, setAuditTaskId] = useState("");
  const [auditEventType, setAuditEventType] = useState("");

  const loadAudit = useCallback(async () => {
    setAuditLoading(true);
    setAuditError("");
    try {
      const params = new URLSearchParams();
      if (auditTraceId.trim()) params.append("trace_id", auditTraceId.trim());
      if (auditTaskId.trim()) params.append("task_id", auditTaskId.trim());
      if (auditEventType.trim()) params.append("event_type", auditEventType.trim());
      params.append("limit", "100");

      const res = await apiRequest(
        `${API_BASE_URL}/admin/audit?${params.toString()}`,
        null,
        "加载审计日志失败"
      );
      setAuditRows(res.data || []);
    } catch (err) {
      setAuditError(err.message);
    } finally {
      setAuditLoading(false);
    }
  }, [auditTraceId, auditTaskId, auditEventType]);

  // 切换页签时按需加载，避免一次性打满接口
  useEffect(() => {
    if (!active) return;
    if (tab === "etl" && !etlData) loadEtl();
    if (tab === "metadata" && metadata.length === 0) loadMetadata();
    if (tab === "knowledge" && docs.length === 0) loadDocs();
    if (tab === "audit" && auditRows.length === 0) loadAudit();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, active]);

  return (
    <>
      <div className="gov-tabs">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            className={`gov-tab ${tab === item.key ? "active" : ""}`}
            onClick={() => setTab(item.key)}
          >
            <strong>{item.label}</strong>
            <span>{item.desc}</span>
          </button>
        ))}
      </div>

      {/* ==================== 数据接入 ETL ==================== */}
      {tab === "etl" && (
        <EtlPanel
          data={etlData}
          loading={etlLoading}
          running={etlRunning}
          note={etlNote}
          error={etlError}
          onRefresh={loadEtl}
          onRun={handleRunEtl}
        />
      )}

      {/* ==================== 元数据字典 ==================== */}
      {tab === "metadata" && (
        <div className="gov-panel">
          <div className="gov-toolbar">
            <div className="gov-toolbar-stats">
              <span>
                受管表 <strong>{tableGroups.length}</strong> 张
              </span>
              <span>
                字段 <strong>{metadata.length}</strong> 个
              </span>
              {lastSyncedAt && <span>最后同步 {lastSyncedAt}</span>}
            </div>
            <button
              type="button"
              className="filter-button primary"
              onClick={handleSync}
              disabled={syncing}
            >
              {syncing ? "同步中…" : "同步元数据"}
            </button>
          </div>

          {syncNote && <div className="gov-note">{syncNote}</div>}
          {metadataError && <div className="error-message">{metadataError}</div>}

          {metadataLoading ? (
            <div className="page-placeholder">
              <p>正在加载元数据字典…</p>
            </div>
          ) : tableGroups.length === 0 ? (
            <div className="page-placeholder">
              <h2>字典为空</h2>
              <p>点击「同步元数据」从 information_schema 采集表结构。</p>
            </div>
          ) : (
            <div className="gov-split">
              <div className="gov-table-list">
                {tableGroups.map((group) => (
                  <div
                    key={group.table}
                    className={`gov-table-item ${
                      group.table === selectedTable ? "active" : ""
                    }`}
                    onClick={() => setSelectedTable(group.table)}
                  >
                    <div className="gov-table-name">{group.table}</div>
                    <div className="gov-table-meta">
                      {group.fields.length} 字段
                      {group.comment ? ` · ${group.comment}` : ""}
                    </div>
                  </div>
                ))}
              </div>

              <div className="gov-table-detail">
                {activeGroup && (
                  <>
                    <div className="gov-detail-head">
                      <h3>{activeGroup.table}</h3>
                      <p>{activeGroup.comment || "（无表注释）"}</p>
                    </div>
                    <div className="task-table-wrapper">
                      <table className="task-table">
                        <thead>
                          <tr>
                            <th>字段名</th>
                            <th>类型</th>
                            <th>含义</th>
                            <th>主键</th>
                            <th>敏感</th>
                          </tr>
                        </thead>
                        <tbody>
                          {activeGroup.fields.map((field) => (
                            <tr key={field.id}>
                              <td className="gov-mono">{field.column_name}</td>
                              <td className="gov-mono">{field.column_type}</td>
                              <td>{field.column_comment || "—"}</td>
                              <td>{Number(field.is_pk) ? "PK" : ""}</td>
                              <td>
                                {Number(field.is_sensitive) ? (
                                  <span className="gov-tag-danger">敏感</span>
                                ) : (
                                  <span className="gov-tag-muted">普通</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ==================== 知识库 ==================== */}
      {tab === "knowledge" && (
        <div className="gov-panel">
          <div className="gov-toolbar">
            <div className="gov-toolbar-stats">
              <span>
                已入库文档 <strong>{docs.length}</strong> 份
              </span>
              <span>
                片段总数{" "}
                <strong>
                  {docs.reduce((sum, d) => sum + (d.chunk_count || 0), 0)}
                </strong>
              </span>
            </div>
            <button
              type="button"
              className="filter-button primary"
              onClick={handleRebuild}
              disabled={rebuilding}
            >
              {rebuilding ? "重建中…" : "重建向量库"}
            </button>
          </div>

          {uploadNote && <div className="gov-note">{uploadNote}</div>}
          {docsError && <div className="error-message">{docsError}</div>}

          <div className="gov-cols">
            <div className="gov-card">
              <h3>上传文档</h3>
              <p className="gov-card-hint">
                支持 Word (.docx) 与文本文件，上传后自动切块并写入向量数据库，
                Agent 生成 SQL 时会按需检索。
              </p>
              <div className="filter-item">
                <label>标题</label>
                <input
                  type="text"
                  placeholder="例如：GMV 统计口径说明（选择文件后自动填充）"
                  value={uploadTitle}
                  onChange={(e) => setUploadTitle(e.target.value)}
                />
              </div>

              <div className="filter-item">
                <label>Word / 文本文件</label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".docx,.txt,.md"
                  onChange={handleFilePick}
                />
                {uploadFile && (
                  <p className="gov-file-meta">
                    {uploadFile.name} ·{" "}
                    {(uploadFile.size / 1024).toFixed(1)} KB
                  </p>
                )}
              </div>

              <button
                type="button"
                className="filter-button primary"
                onClick={handleFileUpload}
                disabled={uploading || !uploadFile}
              >
                {uploading ? "上传中…" : "上传文件并向量化"}
              </button>

              <div className="gov-divider">或直接粘贴文本</div>

              <div className="filter-item">
                <label>正文</label>
                <textarea
                  rows={6}
                  placeholder="粘贴口径说明、指标定义、业务规则…"
                  value={uploadContent}
                  onChange={(e) => setUploadContent(e.target.value)}
                />
              </div>
              <button
                type="button"
                className="filter-button primary"
                onClick={handleUpload}
                disabled={uploading}
              >
                {uploading ? "上传中…" : "上传文本并向量化"}
              </button>
            </div>

            <div className="gov-card">
              <h3>文档列表</h3>
              <p className="gov-card-hint">来源为 MySQL sys_knowledge_docs。</p>
              {docs.length === 0 ? (
                <p className="gov-empty">暂无文档</p>
              ) : (
                <div className="task-table-wrapper">
                  <table className="task-table">
                    <thead>
                      <tr>
                        <th>标题</th>
                        <th>来源</th>
                        <th>片段</th>
                        <th>上传时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {docs.map((doc) => (
                        <tr key={doc.doc_id}>
                          <td>{doc.title}</td>
                          <td>{doc.source_type}</td>
                          <td>{doc.chunk_count}</td>
                          <td>{doc.created_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>

          <div className="gov-card">
            <h3>检索测试</h3>
            <p className="gov-card-hint">
              验证 Agent 调 search_business_docs 时到底会拿到哪些片段。
            </p>
            <div className="gov-search-row">
              <input
                type="text"
                placeholder="例如：GMV 是否包含退款"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleSearch()}
              />
              <select
                value={searchMode}
                onChange={(e) => setSearchMode(e.target.value)}
              >
                {RAG_MODES.map((mode) => (
                  <option key={mode.key} value={mode.key}>
                    {mode.label}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="filter-button primary"
                onClick={handleSearch}
                disabled={searching}
              >
                {searching ? "检索中…" : "检索"}
              </button>
            </div>

            {searchError && <div className="error-message">{searchError}</div>}

            {searchHits.length > 0 && (
              <div className="gov-hits">
                {searchHits.map((hit, index) => (
                  <div className="gov-hit" key={`${hit.title}-${index}`}>
                    <div className="gov-hit-head">
                      <strong>
                        [{index + 1}] {hit.title}
                      </strong>
                      {hit.score !== undefined && hit.score !== null && (
                        <span className="gov-hit-score">
                          score {Number(hit.score).toFixed(4)}
                        </span>
                      )}
                    </div>
                    <p>{hit.content}</p>
                  </div>
                ))}
              </div>
            )}
            {!searching && searchHits.length === 0 && !searchError && (
              <p className="gov-empty">尚无检索结果</p>
            )}
          </div>
        </div>
      )}

      {/* ==================== 审计日志 ==================== */}
      {tab === "audit" && (
        <div className="gov-panel">
          <div className="filter-section gov-audit-filter">
            <div className="filter-item">
              <label>trace_id</label>
              <input
                type="text"
                placeholder="整条链路 ID"
                value={auditTraceId}
                onChange={(e) => setAuditTraceId(e.target.value)}
              />
            </div>
            <div className="filter-item">
              <label>task_id</label>
              <input
                type="text"
                placeholder="任务 ID"
                value={auditTaskId}
                onChange={(e) => setAuditTaskId(e.target.value)}
              />
            </div>
            <div className="filter-item">
              <label>事件类型</label>
              <input
                type="text"
                placeholder="如 execution / approval"
                value={auditEventType}
                onChange={(e) => setAuditEventType(e.target.value)}
              />
            </div>
            <div className="filter-actions">
              <button
                type="button"
                className="filter-button primary"
                onClick={loadAudit}
                disabled={auditLoading}
              >
                {auditLoading ? "查询中…" : "查询"}
              </button>
            </div>
          </div>

          {auditError && <div className="error-message">{auditError}</div>}

          {auditRows.length === 0 ? (
            <div className="page-placeholder">
              <h2>暂无审计记录</h2>
              <p>调整筛选条件，或先跑一次问数生成链路留痕。</p>
            </div>
          ) : (
            <div className="task-table-wrapper">
              <table className="task-table">
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>事件</th>
                    <th>动作</th>
                    <th>操作方</th>
                    <th>风险</th>
                    <th>trace / 详情</th>
                  </tr>
                </thead>
                <tbody>
                  {auditRows.map((row, index) => (
                    <tr key={`${row.trace_id}-${index}`}>
                      <td className="gov-nowrap">{row.created_at}</td>
                      <td>{row.event_type}</td>
                      <td>{row.action}</td>
                      <td>{row.actor}</td>
                      <td>
                        <span
                          className={
                            row.risk_level === "L3"
                              ? "gov-tag-danger"
                              : "gov-tag-muted"
                          }
                        >
                          {row.risk_level}
                        </span>
                      </td>
                      <td className="gov-detail-cell">
                        <div className="gov-mono gov-trace">
                          {row.trace_id || "—"}
                        </div>
                        <div className="gov-detail-text">
                          {formatDetail(row.detail)}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </>
  );
}

export default GovernancePage;
