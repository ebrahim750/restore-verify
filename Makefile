.PHONY: help install test lint fmt sample drill history clean

help: ## Show targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

install: ## Create the venv and install with dev extras
	uv venv --python 3.12
	uv pip install -e ".[dev]"

test: ## Run the test suite
	python -m pytest

lint: ## Lint with ruff
	ruff check src tests

fmt: ## Format with ruff
	ruff format src tests

sample: ## Generate a synthetic backup set for local testing
	python scripts/make_sample_backup.py

drill: ## Run the drill against the sample data
	python -m restore_verify run --config configs/example.yaml

history: ## Show drill history
	python -m restore_verify history --config configs/example.yaml --limit 10

clean: ## Remove generated artefacts
	rm -rf .pytest_cache .ruff_cache restore-history.db examples/backups
