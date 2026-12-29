.PHONY: install lint format typecheck test eval warm-ai-cache check run worker db-up db-down migrate seed frontend-install frontend-build frontend-check gen-api

install:
	uv sync --group dev

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy backend eval

test:
	uv run pytest

eval:
	uv run python -m eval.run

warm-ai-cache:
	uv run python -m backend.app.ai

check: lint typecheck test

run:
	uv run uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000

worker:
	uv run python -m backend.app.worker

db-up:
	docker compose up -d db

db-down:
	docker compose down

migrate:
	uv run alembic upgrade head

seed:
	uv run python -m backend.app.seed

frontend-install:
	cd frontend && npm ci --no-audit --no-fund

frontend-build:
	cd frontend && npm run build

frontend-check:
	cd frontend && npm run check

gen-api:
	cd frontend && npm run gen:api
