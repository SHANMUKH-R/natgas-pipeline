.DEFAULT_GOAL := help
.PHONY: help setup hooks fmt lint check check-py sql-lint sql-fmt test test-unit test-integration run

SQL_DIRS := bronze silver gold quality

help: ## list targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-18s %s\n", $$1, $$2}'

setup: ## install Python 3.12 + locked dependencies into .venv
	uv sync

hooks: ## install the git pre-commit hooks (once per clone)
	uv run pre-commit install

fmt: ## auto-format Python + SQL
	uv run ruff format .
	uv run ruff check --fix .
	uv run sqlfluff fix $(SQL_DIRS)

lint: ## lint Python + SQL
	uv run ruff check .
	uv run sqlfluff lint $(SQL_DIRS)

check-py: ## Python format check + lint
	uv run ruff format --check .
	uv run ruff check .

sql-lint: ## lint SQL files
	uv run sqlfluff lint $(SQL_DIRS)

sql-fmt: ## auto-fix SQL style
	uv run sqlfluff fix $(SQL_DIRS)

check: check-py sql-lint ## everything CI runs on style (run before every push)

test: ## all tests (exit code 5 = no tests collected yet, treated as pass)
	uv run pytest || [ $$? -eq 5 ]

test-unit: ## unit tests only
	uv run pytest tests/unit || [ $$? -eq 5 ]

test-integration: ## integration tests only (needs .env or CI secrets)
	uv run pytest tests/integration -m integration || [ $$? -eq 5 ]

run: ## run one job: make run JOB=bronze/jobs/cftc_ingest.py
	@test -n "$(JOB)" || (echo "usage: make run JOB=<layer>/jobs/<source>_<action>.py" && exit 1)
	uv run python $(JOB)
