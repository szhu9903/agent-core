-- ============================================================================
-- M2 · 工具注册表
--
-- 两张表，一件核心事：**工具的定义从代码里搬进数据里**。
--
--   1. tools         = 工具的元数据（叫什么、干什么、开没开）
--   2. tool_versions = 工具的某一版定义（参数 schema + 执行器引用）
--
-- 三个约束是刻意的：
--   - 版本只增不改：改 schema 就插一行新版本，历史版本永远可查
--   - executor 只存「怎么找到执行代码」的引用，不存代码本身
--   - 删工具走 ON DELETE CASCADE，不留孤立版本
--
-- 执行方式（手工）：
--   psql -U postgres -d agent_core -f app/db/schema.sql
-- ============================================================================

CREATE TABLE tools (
    id          bigserial   PRIMARY KEY,
    name        text        NOT NULL UNIQUE,
    description text        NOT NULL DEFAULT '',
    enabled     boolean     NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tool_versions (
    id           bigserial   PRIMARY KEY,
    tool_id      bigint      NOT NULL REFERENCES tools (id) ON DELETE CASCADE,
    version      integer     NOT NULL,
    input_schema jsonb       NOT NULL,
    executor     jsonb       NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_tool_version UNIQUE (tool_id, version)
);

-- 取「某工具的最新版本」是最热的查询，按 (tool_id, version desc) 建索引
CREATE INDEX idx_tool_versions_tool
    ON tool_versions (tool_id, version DESC);
