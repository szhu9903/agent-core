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
--
-- 前置扩展（每个库一次）：
--   CREATE EXTENSION vector;      -- M3 向量列
--   CREATE EXTENSION pg_trgm;     -- M3 字面召回 word_similarity
--
-- M4 增量（已有库需手工执行一次）：
--   ALTER TABLE tools ADD COLUMN risk_level text NOT NULL DEFAULT 'low';
--   CREATE TABLE tool_calls (...);   -- 见文末 M4 段
-- ============================================================================

CREATE TABLE tools (
    id          bigserial   PRIMARY KEY,
    name        text        NOT NULL UNIQUE,
    description text        NOT NULL DEFAULT '',
    enabled     boolean     NOT NULL DEFAULT true,
    -- low = 直接执行；high = 执行前必须同会话确认
    risk_level  text        NOT NULL DEFAULT 'low',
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

-- ============================================================================
-- M3 · 工具向量
--
-- tool_embeddings = 某个工具版本的描述文本经 embedding 模型算出的向量。
-- 挂在 tool_version_id 上：描述改了 = 发新版本 = 重算向量，旧版本旧向量仍可追溯。
-- 这是派生数据：丢了 / 换 embedding 模型，重跑 `make embed-tools` 即可。
-- ============================================================================

CREATE TABLE tool_embeddings (
    tool_version_id bigint      PRIMARY KEY REFERENCES tool_versions (id) ON DELETE CASCADE,
    embedding       vector(512) NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- HNSW 近似最近邻索引（余弦距离）；62 行时规划器可能仍走顺序扫描，量大了才生效
CREATE INDEX idx_tool_embeddings_hnsw
    ON tool_embeddings USING hnsw (embedding vector_cosine_ops);

-- ============================================================================
-- M4 · 工具网关审计
--
-- tool_calls = 每一次经过网关的工具调用尝试（成功、失败、校验不通过、被用户拒绝、
-- 等待确认超时等）。只追加 + 收尾更新状态，不改历史。
--
-- 先插一行 running 再执行，执行完更新结果：M5 恢复时能据此对账
-- 「这次调用到底有没有执行过」，而不是只看成功记录。
-- ============================================================================

CREATE TABLE tool_calls (
    id              bigserial   PRIMARY KEY,                  -- 自增主键
    session_id      text        NOT NULL,                     -- 所属会话 id
    call_id         text        NOT NULL,                     -- 模型返回的工具调用 id（同一次会话内唯一）
    tool_name       text        NOT NULL,                     -- 工具名
    tool_version    integer,                                  -- 执行时的工具版本；工具不存在等被拒情况为空
    risk_level      text        NOT NULL DEFAULT 'low',       -- 调用时工具的风险等级：low / high
    arguments       jsonb       NOT NULL DEFAULT '{}'::jsonb, -- 模型传入的参数（JSON 对象）
    result          text,                                     -- 工具返回内容；失败时是回灌给模型的错误提示
    error           text,                                     -- 失败原因码：unknown_tool / out_of_scope / executor_not_implemented / bad_arguments / denied / timeout / cancelled / exception
    status          text        NOT NULL,                     -- 调用状态：running / success / failed / rejected / denied / timeout / cancelled / cached
    elapsed_ms      integer     NOT NULL DEFAULT 0,           -- 执行耗时（毫秒）
    idempotency_key text,                                     -- 幂等键；同键已有 success 记录时不再重复执行
    created_at      timestamptz NOT NULL DEFAULT now(),       -- 调用开始时间
    finished_at     timestamptz                               -- 调用结束时间；running 时为空
);

CREATE INDEX idx_tool_calls_session
    ON tool_calls (session_id, created_at DESC);

CREATE INDEX idx_tool_calls_idempotency
    ON tool_calls (idempotency_key)
    WHERE idempotency_key IS NOT NULL;
