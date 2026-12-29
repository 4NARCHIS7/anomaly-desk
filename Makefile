.PHONY: install lint format typecheck test check run db-up db-down migrate seed

install:
	uv sync --group dev

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy backend

test:
	uv run pytest

check: lint typecheck test

run:
	uv run uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000

db-up:
	docker compose up -d db

db-down:
	docker compose down

migrate:
	uv run alembic upgrade head

seed:
	uv run python -m backend.app.seed
