-- ============================================================
-- 电商数据智能分析平台 · 建表脚本
-- 数据库：multi_agent_db
-- 命名规范：英文表名 + 中文字段名
-- 分层：ODS(原始快照) -> DWD(订单明细) -> DWS(达人日汇总) -> ADS(达人月榜)
-- 说明：仅新增表，不 DROP 任何现有对象；旧的 ods_posts 等表保留
-- ============================================================

CREATE DATABASE IF NOT EXISTS `multi_agent_db`
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE `multi_agent_db`;

-- ------------------------------------------------------------
-- 1. ODS 层：原始订单快照
--    一单一行，保留数据源原始 JSON，不解析、不清洗
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `ods_orders_raw` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `数据来源` VARCHAR(32) NOT NULL COMMENT '来源平台：抖店/微信/小红书',
  `源记录ID` VARCHAR(64) NOT NULL COMMENT '数据源中的原始订单ID',
  `原始数据` JSON NOT NULL COMMENT '未解析的原始订单JSON',
  `摄入时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '写入时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_source_record` (`数据来源`, `源记录ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ODS 原始订单快照表';

-- ------------------------------------------------------------
-- 2. DWD 层：订单明细宽表（核心 30 字段）
--    维度 18 + 度量 10 + 系统 2
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `dwd_orders` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',

  `订单ID` VARCHAR(64) NOT NULL COMMENT '主订单ID',
  `子订单ID` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '子订单ID，无则为空',
  `平台` VARCHAR(16) NOT NULL COMMENT '抖店/微信/小红书',
  `店铺ID` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '店铺ID',
  `用户ID` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '用户唯一标识',
  `商品ID` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '商品ID',
  `SKU` VARCHAR(64) NOT NULL DEFAULT '' COMMENT 'SKU ID',
  `商品名称` VARCHAR(255) NOT NULL DEFAULT '' COMMENT '商品名称',
  `达人UID` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '达人ID，小店自卖记为0',
  `达人名称` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '达人昵称',
  `订单状态` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '订单状态',
  `售后状态` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '售后状态，无则为空',
  `支付方式` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '支付方式',
  `提交时间` DATETIME DEFAULT NULL COMMENT '订单提交时间',
  `支付时间` DATETIME DEFAULT NULL COMMENT '订单支付时间',
  `收件省份` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '收件人省份',
  `收件城市` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '收件人城市',
  `数据来源` VARCHAR(32) NOT NULL DEFAULT '' COMMENT '数据来源系统',

  `购买数量` DECIMAL(18,0) NOT NULL DEFAULT 0 COMMENT '商品数量',
  `订单总额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '订单总金额(GMV，元)',
  `商家实收` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '商家实收金额(元)',
  `买家实付` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '买家实付金额(元)',
  `退款金额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '退款金额(元)',
  `结算金额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '结算金额(元)',
  `达人佣金` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '达人佣金(元)',
  `平台佣金` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '平台佣金(元)',
  `运费` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '运费(元)',
  `优惠金额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '优惠总金额(元)',

  `创建时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '记录创建时间',
  `更新时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '记录更新时间',

  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_order` (`订单ID`, `平台`, `子订单ID`),
  KEY `idx_platform_time` (`平台`, `提交时间`),
  KEY `idx_kol` (`达人UID`),
  KEY `idx_submit_time` (`提交时间`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='DWD 电商订单明细宽表';

-- ------------------------------------------------------------
-- 3. DWS 层：达人 x 日期 x 平台 日汇总
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `dws_kol_daily` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `统计日期` DATE NOT NULL COMMENT '统计日期',
  `平台` VARCHAR(16) NOT NULL COMMENT '抖店/微信/小红书',
  `达人UID` VARCHAR(64) NOT NULL COMMENT '达人ID',
  `达人名称` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '达人昵称',
  `支付订单数` INT NOT NULL DEFAULT 0 COMMENT '支付成功订单数',
  `销量` DECIMAL(18,0) NOT NULL DEFAULT 0 COMMENT '商品销量',
  `GMV` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '订单总额(元)',
  `实付金额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '买家实付金额(元)',
  `退款金额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '退款金额(元)',
  `净GMV` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT 'GMV减退款(元)',
  `达人佣金` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '达人佣金(元)',
  `创建时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '记录创建时间',
  `更新时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '记录更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_kol_day` (`统计日期`, `平台`, `达人UID`),
  KEY `idx_date` (`统计日期`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='DWS 达人日汇总表';

-- ------------------------------------------------------------
-- 4. ADS 层：达人月度榜单
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `ads_kol_rank` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `统计月份` CHAR(7) NOT NULL COMMENT '统计月份，格式 YYYY-MM',
  `平台` VARCHAR(16) NOT NULL COMMENT '抖店/微信/小红书',
  `达人UID` VARCHAR(64) NOT NULL COMMENT '达人ID',
  `达人名称` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '达人昵称',
  `月度GMV` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '当月GMV(元)',
  `支付订单数` INT NOT NULL DEFAULT 0 COMMENT '当月支付订单数',
  `退货率` DECIMAL(8,4) NOT NULL DEFAULT 0.0000 COMMENT '退款订单占比',
  `排名` INT NOT NULL DEFAULT 0 COMMENT '当月GMV排名',
  `创建时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '记录创建时间',
  `更新时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '记录更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_kol_month` (`统计月份`, `平台`, `达人UID`),
  KEY `idx_rank` (`统计月份`, `平台`, `排名`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='ADS 达人月度榜单表';

-- ------------------------------------------------------------
-- 5. DIM 层：商品维表（平台 x 商品ID）
--    从 DWD 聚合出商品的累计表现，供"某商品卖得怎么样"类问题直查
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `dim_product` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `平台` VARCHAR(16) NOT NULL COMMENT '抖店/微信/小红书',
  `商品ID` VARCHAR(64) NOT NULL COMMENT '商品ID',
  `商品名称` VARCHAR(255) NOT NULL DEFAULT '' COMMENT '商品名称（取最新）',
  `总销量` DECIMAL(18,0) NOT NULL DEFAULT 0 COMMENT '累计支付销量',
  `总GMV` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '累计订单总额(元)',
  `总实付金额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '累计买家实付(元)',
  `总退款金额` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '累计退款(元)',
  `最早成交时间` DATETIME DEFAULT NULL COMMENT '最早支付时间',
  `最后成交时间` DATETIME DEFAULT NULL COMMENT '最后支付时间',
  `创建时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '记录创建时间',
  `更新时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '记录更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_platform_product` (`平台`, `商品ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='DIM 商品维度表';

-- ------------------------------------------------------------
-- 6. DIM 层：达人维表（平台 x 达人UID）
--    从 DWD 聚合出达人的累计表现，供"某达人带货能力"类问题直查
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `dim_kol` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `平台` VARCHAR(16) NOT NULL COMMENT '抖店/微信/小红书',
  `达人UID` VARCHAR(64) NOT NULL COMMENT '达人ID',
  `达人名称` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '达人名称（取最新）',
  `支付订单数` INT NOT NULL DEFAULT 0 COMMENT '累计支付订单数',
  `总销量` DECIMAL(18,0) NOT NULL DEFAULT 0 COMMENT '累计销量',
  `总GMV` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '累计订单总额(元)',
  `净GMV` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '累计GMV减退款(元)',
  `总佣金` DECIMAL(18,2) NOT NULL DEFAULT 0.00 COMMENT '累计达人佣金(元)',
  `退货率` DECIMAL(8,4) NOT NULL DEFAULT 0.0000 COMMENT '退款订单占比',
  `最早成交时间` DATETIME DEFAULT NULL COMMENT '最早支付时间',
  `最后成交时间` DATETIME DEFAULT NULL COMMENT '最后支付时间',
  `创建时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '记录创建时间',
  `更新时间` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '记录更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_platform_kol` (`平台`, `达人UID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='DIM 达人维度表';

-- ============================================================
-- 企业治理层（表名统一 sys_ 前缀，英文字段名，与其他层区分）
-- ============================================================

-- ------------------------------------------------------------
-- 7. 元数据字典：从 information_schema 自动采集全部业务表结构
--    为 Text-to-SQL 提供结构化 Schema 上下文
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `sys_metadata_dict` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
  `table_name` VARCHAR(128) NOT NULL COMMENT '表英文名',
  `table_comment` VARCHAR(256) DEFAULT NULL COMMENT '表业务含义',
  `column_name` VARCHAR(128) NOT NULL COMMENT '字段英文名',
  `column_type` VARCHAR(64) DEFAULT NULL COMMENT '字段类型',
  `column_comment` TEXT COMMENT '字段业务口径',
  `is_pk` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否主键',
  `is_nullable` VARCHAR(10) NOT NULL DEFAULT 'YES' COMMENT '是否可空',
  `column_order` INT NOT NULL DEFAULT 0 COMMENT '字段顺序',
  `security_level` VARCHAR(16) NOT NULL DEFAULT 'L1' COMMENT '安全等级 L1公开/L2内部/L3敏感',
  `is_sensitive` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否敏感字段',
  `data_owner` VARCHAR(64) NOT NULL DEFAULT 'DataTeam' COMMENT '数据负责人',
  `tag_list` VARCHAR(255) DEFAULT NULL COMMENT '业务标签',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '采集时间',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_table_column` (`table_name`, `column_name`),
  KEY `idx_table` (`table_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统-元数据字典表';

-- ------------------------------------------------------------
-- 8. RAG 知识库：文档表 + 切块表
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `sys_knowledge_docs` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
  `doc_id` VARCHAR(64) NOT NULL COMMENT '文档唯一ID',
  `title` VARCHAR(255) NOT NULL COMMENT '文档标题',
  `source_type` VARCHAR(32) NOT NULL DEFAULT 'text' COMMENT '来源类型 text/md/json',
  `content` LONGTEXT NOT NULL COMMENT '文档全文',
  `chunk_count` INT NOT NULL DEFAULT 0 COMMENT '切块数量',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '上传时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_doc_id` (`doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统-RAG文档表';

CREATE TABLE IF NOT EXISTS `sys_knowledge_chunks` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
  `doc_id` VARCHAR(64) NOT NULL COMMENT '所属文档ID',
  `chunk_index` INT NOT NULL COMMENT '切块序号',
  `content` TEXT NOT NULL COMMENT '切块内容',
  `embedding` LONGTEXT NOT NULL COMMENT '向量（JSON数组）',
  `embedding_model` VARCHAR(64) NOT NULL DEFAULT 'hash' COMMENT '向量模型标识 hash/BAAI-bge-small-zh-v1.5',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_doc_chunk` (`doc_id`, `chunk_index`),
  KEY `idx_doc` (`doc_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统-RAG切块向量表';

-- ------------------------------------------------------------
-- 9. 审计日志：全链路治理事件（入口/权限/执行/QA/输出）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `sys_audit_log` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
  `trace_id` VARCHAR(64) NOT NULL COMMENT '链路追踪ID',
  `task_id` VARCHAR(64) DEFAULT NULL COMMENT '关联任务ID',
  `event_type` VARCHAR(32) NOT NULL COMMENT '事件类型 entry/permission/execution/qa/output',
  `actor` VARCHAR(64) NOT NULL DEFAULT 'system' COMMENT '操作者',
  `action` VARCHAR(255) NOT NULL COMMENT '操作描述',
  `detail` JSON DEFAULT NULL COMMENT '事件详情',
  `risk_level` VARCHAR(16) NOT NULL DEFAULT 'L1' COMMENT '风险等级 L1/L2/L3',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '事件时间',
  PRIMARY KEY (`id`),
  KEY `idx_trace` (`trace_id`),
  KEY `idx_task` (`task_id`),
  KEY `idx_event` (`event_type`),
  KEY `idx_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统-全链路审计日志表';

-- ------------------------------------------------------------
-- 10. 增量同步水位线：记录每个数据源已成功同步到的最大业务时间
--     增量采集的窗口起点由它算出，只在 ETL 全流程成功后才推进
-- ------------------------------------------------------------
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='系统-增量同步水位线表';

-- ------------------------------------------------------------
-- 11. 业务运行表：任务状态、对话消息、模型用量
--     这三张表原先只在开发机上手工创建，新环境克隆后必须补上，
--     否则 /chat 与 /metrics/quality 会直接报表不存在。
-- ------------------------------------------------------------

-- 工作流任务：一行一个任务，state_json 保存完整状态（断点续跑的依据）
CREATE TABLE IF NOT EXISTS `workflow_runs` (
  `task_id` VARCHAR(36) NOT NULL COMMENT '工作流任务唯一ID',
  `question` TEXT NOT NULL COMMENT '用户原始问题',
  `task_type` VARCHAR(30) DEFAULT NULL COMMENT '任务类型 sql/analysis/chat/clarification/reject',
  `status` VARCHAR(30) NOT NULL DEFAULT 'pending' COMMENT '工作流状态',
  `state_json` LONGTEXT NOT NULL COMMENT '完整工作流状态JSON',
  `error` TEXT COMMENT '错误信息',
  `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `updated_at` DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '最后更新时间',
  `execution_token` VARCHAR(36) DEFAULT NULL COMMENT '当前工作流执行者唯一标识（租约持有者）',
  `lease_expires_at` DATETIME DEFAULT NULL COMMENT '执行租约过期时间',
  PRIMARY KEY (`task_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='业务-工作流任务状态表';

-- 会话消息：多轮对话的原文，assistant 消息为压缩后的摘要
CREATE TABLE IF NOT EXISTS `conversation_messages` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `conversation_id` VARCHAR(100) NOT NULL COMMENT '会话ID',
  `task_id` VARCHAR(100) DEFAULT NULL COMMENT '关联任务ID',
  `role` VARCHAR(20) NOT NULL COMMENT 'user/assistant',
  `content` LONGTEXT NOT NULL COMMENT '消息内容',
  `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_conversation_id` (`conversation_id`),
  KEY `idx_task_id` (`task_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='业务-会话消息表';

-- 模型用量：每次调用一行，成本 = token × 单价，评测任务靠 task_id 前缀区分
CREATE TABLE IF NOT EXISTS `llm_usage_logs` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `task_id` VARCHAR(100) DEFAULT NULL COMMENT '关联任务ID，评测任务形如 eval-{run_id}-{case}',
  `agent_name` VARCHAR(100) NOT NULL COMMENT '调用方 Agent',
  `model_name` VARCHAR(100) NOT NULL COMMENT '模型名',
  `prompt_tokens` INT NOT NULL DEFAULT 0,
  `completion_tokens` INT NOT NULL DEFAULT 0,
  `total_tokens` INT NOT NULL DEFAULT 0,
  `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
  `input_price_per_million` DECIMAL(12,6) DEFAULT 2.000000 COMMENT '输入单价（元/百万token）',
  `output_price_per_million` DECIMAL(12,6) DEFAULT 8.000000 COMMENT '输出单价（元/百万token）',
  `estimated_cost_rmb` DECIMAL(12,8) DEFAULT 0.00000000 COMMENT '估算成本（元）',
  PRIMARY KEY (`id`),
  KEY `idx_task_id` (`task_id`),
  KEY `idx_agent_name` (`agent_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='业务-模型用量与成本表';
