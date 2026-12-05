ifeq ($(OS),Windows_NT)
PYTHON_SYSTEM ?= python
else
PYTHON_SYSTEM ?= python3
endif
VENV_PYTHON := $(firstword $(wildcard backend/.venv/bin/python backend/.venv/Scripts/python.exe))
PYTHON ?= $(or $(VENV_PYTHON),$(PYTHON_SYSTEM))
NPM ?= npm
APP_VERSION := $(shell sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' package.json)
export APP_VERSION

PYTEST := $(PYTHON) -m pytest -c backend/pyproject.toml --rootdir backend
FAST_MARKERS := not slow and not gpu and not gemini
COMPOSE := docker compose
COMPOSE_PROD := docker compose -f docker-compose.prod.yml --env-file .env.production

.PHONY: help install backend-install backend-deps web-install api worker web init-db \
	contract openapi models user test test-backend test-web typecheck build lint-backend check dashes version \
	up down logs image prod-up prod-init-db prod-user prod-models prod-down prod-logs deploy-web

help: ## List the available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

install: backend-install web-install ## Install the backend and frontend dependencies

backend-install: ## Create backend/.venv and install the backend and test dependencies
	$(PYTHON_SYSTEM) -m venv backend/.venv
	@$(MAKE) --no-print-directory backend-deps

backend-deps:
	$(PYTHON) -m pip install -r backend/requirements-dev.txt

web-install: ## Install the frontend dependencies from the lockfile
	$(NPM) --prefix frontend ci

api: ## Run the API on 127.0.0.1:8100 with reload and no access log
	$(PYTHON) -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8100 --reload --reload-dir backend/app --no-access-log

worker: ## Run the standalone job worker
	PYTHONPATH=backend $(PYTHON) -m app.jobs.worker

web: ## Run the web dev server on :5173, proxying /api and /files to :8100
	$(NPM) --prefix frontend run dev

init-db: ## Create missing tables and run the start-up hooks
	PYTHONPATH=backend $(PYTHON) -m app.scripts.init_db

contract: ## Export the enum and permission fixture that the frontend tests compare against
	PYTHONPATH=backend $(PYTHON) -m app.scripts.export_contract

openapi: ## Export docs/openapi.json, then regenerate and check the frontend API types
	PYTHONPATH=backend $(PYTHON) -m app.scripts.export_openapi
	$(NPM) --prefix frontend run gen:api
	$(NPM) --prefix frontend run check:api

models: ## Download the optional CPU model files into MODELS_DIR
	PYTHONPATH=backend $(PYTHON) -m app.scripts.download_models

user: ## Create or update a user, with ARGS such as '--email a@example.com --org-name Melati'
	PYTHONPATH=backend $(PYTHON) -m app.scripts.create_user $(ARGS)

test: test-backend test-web ## Backend and frontend unit tests

test-backend: ## Backend tests without the slow, gpu and gemini markers
	$(PYTEST) backend/tests -m "$(FAST_MARKERS)"

test-web: ## Frontend unit tests
	$(NPM) --prefix frontend test

typecheck: ## Frontend typecheck
	$(NPM) --prefix frontend run typecheck

build: ## Frontend production build
	$(NPM) --prefix frontend run build

lint-backend: ## Ruff over the backend; CI does not gate on it until the existing findings are cleared
	$(PYTHON) -m ruff check backend

check: dashes test-backend typecheck test-web build ## Everything CI runs

dashes: ## Fail when a tracked or new file contains an em dash
	@! git grep -nIF --untracked "$$(printf '\342\200\224')"

version: ## Print the version from package.json
	@echo $(APP_VERSION)

up: ## Start postgres, init-db, the API on 127.0.0.1:8100 and the worker
	$(COMPOSE) up -d --build

down: ## Stop the local stack, keeping its volumes
	$(COMPOSE) down

logs: ## Tail the local stack logs
	$(COMPOSE) logs -f --tail 200

image: ## Build the backend image tagged with the package.json version
	docker build --build-arg APP_VERSION=$(APP_VERSION) -t decor-visualizer-api:$(APP_VERSION) backend

prod-up: ## On the host: build, run init-db, then start the API, worker and tunnel
	$(COMPOSE_PROD) up -d --build

prod-init-db: ## On the host: run init-db again without restarting anything
	$(COMPOSE_PROD) run --rm init-db

prod-user: ## On the host: create or update a user, with ARGS as for user
	$(COMPOSE_PROD) run --rm --no-deps api python -m app.scripts.create_user $(ARGS)

prod-models: ## On the host: download the optional CPU model files into the data volume
	$(COMPOSE_PROD) run --rm --no-deps api python -m app.scripts.download_models

prod-down: ## On the host: stop the production stack
	$(COMPOSE_PROD) down

prod-logs: ## On the host: tail the production logs
	$(COMPOSE_PROD) logs -f --tail 200

deploy-web: ## Build and deploy the frontend Worker to decor.weaveward.com
	$(NPM) --prefix frontend run deploy
