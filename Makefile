.DEFAULT_GOAL := help
PYTHON ?= python3
VENV ?= .venv
BIN := $(VENV)/bin

.PHONY: help venv install lint format test test-unit coverage run seed up down logs clean

help: ## List the available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

venv: ## Create the virtual environment
	$(PYTHON) -m venv $(VENV)

install: venv ## Install the package with dev dependencies (editable)
	$(BIN)/pip install -e ".[dev]"

lint: ## Lint and check formatting (same as CI)
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

format: ## Auto-fix lint issues and format the code
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

test: ## Run every test (needs MongoDB on TEST_MONGO_URI)
	$(BIN)/pytest

test-unit: ## Run only the database-free unit tests
	$(BIN)/pytest tests/test_models.py tests/test_stats.py tests/test_ratings.py

coverage: ## Run the tests with a coverage report
	$(BIN)/pytest --cov --cov-report=term-missing

run: ## Start the development server on :5000
	$(BIN)/flask --app robotica run --debug

seed: ## Load the fictional sample competition
	$(BIN)/flask --app robotica seed

up: ## Start MongoDB + API with Docker Compose
	docker compose up --build -d

down: ## Stop the Docker Compose stack
	docker compose down

logs: ## Follow the API logs
	docker compose logs -f api

clean: ## Remove caches and build artifacts
	rm -rf .pytest_cache .ruff_cache .coverage htmlcov build dist *.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
