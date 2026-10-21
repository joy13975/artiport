.PHONY: check test serve renderer build
check:
	uv run ruff check src tests
	uv run ruff format --check src tests
test:
	mkdir -p .pytest_cache/tmp
	PYTEST_DEBUG_TEMPROOT="$(CURDIR)/.pytest_cache/tmp" uv run pytest -xq
serve:
	uv run artiport serve
renderer:
	uv run artiport renderer
build:
	docker compose build
