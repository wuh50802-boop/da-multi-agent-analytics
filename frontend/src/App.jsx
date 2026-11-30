import "./App.css";
import { useState } from "react";
import OverviewPage from "./pages/OverviewPage";
import DataIngestionPage from "./pages/DataIngestionPage";
import TasksPage from "./pages/TasksPage";
import AgentsPage from "./pages/AgentsPage";
import QualityPage from "./pages/QualityPage";
import GovernancePage from "./pages/GovernancePage";
import { NAV_ITEMS, PAGE_TITLES } from "./constants";

/**
 * 页面容器：切换标签时保留组件状态（对话内容、筛选条件不丢），
 * 只通过 display 控制显隐，避免重新挂载带来的状态重置。
 */
function PageSlot({ active, children }) {
  return <div style={{ display: active ? "block" : "none" }}>{children}</div>;
}

function App() {
  // 当前页面
  const [currentPage, setCurrentPage] = useState("overview");

  return (
    <div className="dashboard">
      {/* 左侧导航栏 */}
      <aside className="sidebar">
        <div className="logo">
          <span className="logo-icon">AI</span>
          <span>Data Platform</span>
        </div>

        <div className="nav-title">工作空间</div>

        <nav>
          {NAV_ITEMS.map((item) => (
            <div
              key={item.key}
              className={`nav-item ${currentPage === item.key ? "active" : ""}`}
              onClick={() => setCurrentPage(item.key)}
            >
              <span>{item.icon}</span>
              <span>{item.label}</span>
            </div>
          ))}
        </nav>

        <div className="sidebar-bottom">
          Multi-Agent Workflow
          <br />
          <span>电商数据智能分析平台</span>
        </div>
      </aside>

      {/* 右侧主区域 */}
      <main className="main-content">
        <header className="topbar">
          <div>
            <h2>{PAGE_TITLES[currentPage] || "数据总览"}</h2>

            <p>Multi-Agent 电商数据智能分析平台</p>
          </div>

          <div className="user-info">
            <span className="status-dot"></span>
            系统运行中
          </div>
        </header>

        <section className="content">
          <PageSlot active={currentPage === "overview"}>
            <OverviewPage />
          </PageSlot>

          <PageSlot active={currentPage === "ingestion"}>
            <DataIngestionPage active={currentPage === "ingestion"} />
          </PageSlot>

          <PageSlot active={currentPage === "tasks"}>
            <TasksPage active={currentPage === "tasks"} />
          </PageSlot>

          <PageSlot active={currentPage === "agents"}>
            <AgentsPage active={currentPage === "agents"} />
          </PageSlot>

          <PageSlot active={currentPage === "quality"}>
            <QualityPage active={currentPage === "quality"} />
          </PageSlot>

          <PageSlot active={currentPage === "governance"}>
            <GovernancePage active={currentPage === "governance"} />
          </PageSlot>
        </section>
      </main>
    </div>
  );
}

export default App;
