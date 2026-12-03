-- ClaimFlow 首次初始化时启用 pgvector；API / worker 启动时会再确认一次扩展是否可用。
CREATE EXTENSION IF NOT EXISTS vector;
