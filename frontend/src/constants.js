// 侧边导航配置
export const NAV_ITEMS = [
  { key: "overview", icon: "▦", label: "数据总览" },
  { key: "ingestion", icon: "⇅", label: "数据接入" },
  { key: "tasks", icon: "☷", label: "任务管理" },
  { key: "agents", icon: "◈", label: "Agent 分析" },
  { key: "quality", icon: "◎", label: "质量与成本" },
  { key: "governance", icon: "⚙", label: "治理台" },
];

// 页面标题
export const PAGE_TITLES = {
  overview: "数据总览",
  ingestion: "数据接入",
  tasks: "任务管理",
  agents: "Agent 分析",
  quality: "质量与成本",
  governance: "治理台",
};

// 工作流步骤配置（任务详情弹窗与 Agent 执行面板共用）
export const WORKFLOW_STEPS = [
  { key: "routing", label: "任务路由" },
  { key: "sql_generation", label: "SQL 生成" },
  { key: "sql_execution", label: "SQL 执行" },
  { key: "report_generation", label: "报告生成" },
  { key: "qa_review", label: "质量检查" },
];
