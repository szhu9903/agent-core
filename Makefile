# ==============================================================================
# Makefile (uv 版本)
# 所有命令通过 uv run 执行，自动使用 .venv 和 .env，不需要手动 activate。
# ==============================================================================

.PHONY: help init sync lock lint fmt type-check test test-cov run serve clean check db-seed embed-tools

# ── Help ──────────────────────────────────────────────────────────────────────
help:  ## 显示所有可用命令
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-16s\033[0m %s\n", $$1, $$2}'

# ==============================================================================
# 环境
# ==============================================================================

init:  ## 首次初始化：建 .env、装依赖
	@test -f .env || (cp .env.example .env && echo "✅  .env created from .env.example（记得填 Key）")
	uv sync --extra dev
	@echo "✅  Done. 填好 .env 里的 Key / BASE_URL / 模型名，然后 'make run'。"

sync:  ## 按 uv.lock 重建环境
	uv sync --extra dev

lock:  ## 依赖变更后重新生成 uv.lock
	uv lock

# ==============================================================================
# 质量
# ==============================================================================

lint:  ## ruff 检查
	uv run ruff check app tests

fmt:  ## ruff 自动修复 + 格式化
	uv run ruff check --fix app tests
	uv run ruff format app tests

type-check:  ## mypy
	uv run mypy app

test:  ## 跑测试（不需要 Key，不花钱）
	uv run pytest

test-cov:  ## 带覆盖率
	uv run pytest --cov=app --cov-report=term-missing

check: lint test  ## lint + test（提交前跑这个）

# ==============================================================================
# 数据库（M2：工具定义存 PG）
# ==============================================================================

db-seed:  ## 把内置工具定义写进库（表需先手工建好：psql -f app/db/schema.sql）
	uv run python -m app.db.seed_tools

embed-tools:  ## 为启用工具算描述向量（需先建好 tool_embeddings 表）
	uv run python -m app.db.embed_tools

# ==============================================================================
# 运行
# ==============================================================================

run:  ## REPL（读 .env 里的真实模型）
	uv run python -m app.cli

serve:  ## 起 SSE 服务 → http://127.0.0.1:8080
	uv run uvicorn app.server:app --reload --port 8080

clean:  ## 清缓存（不删 .venv）
	rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov .coverage
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
