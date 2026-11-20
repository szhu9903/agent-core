# ==============================================================================
# Makefile (uv 版本)
# 所有命令通过 uv run 执行，自动使用 .venv 和 .env，不需要手动 activate。
# ==============================================================================

.PHONY: help init sync lock lint fmt type-check test test-cov run serve clean check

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
	@echo "✅  Done. 先跑 'make run' 看离线模式是否通。"

sync:  ## 按 uv.lock 重建环境
	uv sync --extra dev

lock:  ## 依赖变更后重新生成 uv.lock
	uv lock

# ==============================================================================
# 质量
# ==============================================================================

lint:  ## ruff 检查
	uv run ruff check src tests

fmt:  ## ruff 自动修复 + 格式化
	uv run ruff check --fix src tests
	uv run ruff format src tests

type-check:  ## mypy
	uv run mypy src

test:  ## 跑测试（全部离线，不需要 Key）
	uv run pytest

test-cov:  ## 带覆盖率
	uv run pytest --cov=agent_core --cov-report=term-missing

check: lint test  ## lint + test（提交前跑这个）

# ==============================================================================
# 运行
# ==============================================================================

run:  ## 离线 REPL（不联网，含一次工具调用）
	uv run python -m agent_core.cli --fake

serve:  ## 起 SSE 服务 → http://127.0.0.1:8080
	uv run uvicorn agent_core.server:app --reload --port 8080

clean:  ## 清缓存（不删 .venv）
	rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov .coverage
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
