.PHONY: check sync lint format format-check typecheck test

check: lint format-check typecheck test

sync:
	uv sync --locked

lint:
	uv run --locked ruff check

format:
	uv run --locked ruff format

format-check:
	uv run --locked ruff format --check

typecheck:
	uv run --locked mypy

test:
	uv run --locked pytest
