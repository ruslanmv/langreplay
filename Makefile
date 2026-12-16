# LangReplay developer tasks. `make` (or `make help`) lists them.
#
# Needs GNU Make, Python 3.10+, and for the container targets Docker with Compose v2. Works on Linux, macOS and WSL.
# Every setting can be overridden on the command line, for example:
#   make start PORT=7400 PROJECT=~/work/my-agent
#
# The container listens on 127.0.0.1 only. When PORT is taken (here, by Docker, or on WSL by a Windows program),
# the next free port is used, and the choice is kept in .run/langreplay.env so the address stays the same.

SHELL := /usr/bin/env bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

# ---- settings -----------------------------------------------------------------------------------------------------
# The Python that creates the virtual environment.
PYTHON ?= python3
# The virtual environment.
VENV ?= .venv
# The port to try first for the web app; the next free one is used when it is taken.
PORT ?= 7340
# The LangReplay project the web app serves (a folder with langreplay.yaml). Empty: the last one, else the demo.
PROJECT ?=
# The container image.
IMAGE ?= langreplay:dev
# Docker Compose v2.
COMPOSE ?= docker compose

VPY := $(VENV)/bin/python
UV := $(shell command -v uv 2>/dev/null)
DEMO_DIR := .run/demo
# An explicit PORT=... beats the port remembered from the last start.
PORT_FROM_CLI := $(if $(filter command line,$(origin PORT)),1,)
CONTAINER := PORT='$(PORT)' PORT_FROM_CLI='$(PORT_FROM_CLI)' PROJECT='$(PROJECT)' IMAGE='$(IMAGE)' COMPOSE='$(COMPOSE)' PYTHON='$(PYTHON)' bash scripts/container.sh
export UV_LINK_MODE := copy

.PHONY: help install venv image test lint check demo ui mcp dist start stop restart status logs port clean distclean

help: ## Show this list
	@awk 'BEGIN {FS = ":.*## "; print "LangReplay: make <target> [PORT=7340] [PROJECT=path]\n"} \
	  /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# ---- install ------------------------------------------------------------------------------------------------------
install: venv image ## Install everything: the Python environment, and the container image when Docker is there

venv: $(VENV)/.installed ## Create .venv and install LangReplay in it, editable, with its dev tools

$(VENV)/.installed: pyproject.toml setup.py
	@if [ ! -x "$(VPY)" ]; then \
	  echo "creating $(VENV) with $(if $(UV),uv,$(PYTHON) -m venv)"; \
	  $(if $(UV),$(UV) venv --quiet --python $(PYTHON) $(VENV),$(PYTHON) -m venv $(VENV)); \
	fi
	@$(if $(UV),VIRTUAL_ENV=$(VENV) $(UV) pip install --quiet -e ".[dev]",$(VPY) -m pip install --quiet --upgrade pip && $(VPY) -m pip install --quiet -e ".[dev]")
	@touch $@
	@echo "installed: $$($(VPY) -m langreplay --version) in $(VENV)"

image: ## Build the container image (skipped, with a note, when Docker is not available)
	@if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then \
	  LANGREPLAY_IMAGE='$(IMAGE)' $(COMPOSE) --progress quiet build ui && echo "image: $(IMAGE)"; \
	else \
	  echo "image: skipped, Docker is not running (make start needs it; make ui runs without it)"; \
	fi

# ---- develop ------------------------------------------------------------------------------------------------------
test: venv ## Run the test suite
	@$(VPY) -m pytest

lint: venv ## Check the code with ruff
	@$(VPY) -m ruff check src tests scripts

check: lint test ## Lint, then test

demo: venv ## Run the offline demo in .run/demo-cli (rebuilt each time; the web app's .run/demo is left alone)
	@rm -rf .run/demo-cli && mkdir -p .run/demo-cli
	@$(VPY) -m langreplay -C .run/demo-cli demo

ui: venv ## Run the web app here, without a container, on a free port (Ctrl+C stops it)
	@project='$(or $(PROJECT),$(DEMO_DIR))'; \
	if [ ! -f "$$project/langreplay.yaml" ]; then \
	  [ "$$project" = "$(DEMO_DIR)" ] || { echo "error: $$project has no langreplay.yaml" >&2; exit 1; }; \
	  mkdir -p $(DEMO_DIR) && $(VPY) -m langreplay -C $(DEMO_DIR) demo >/dev/null; \
	fi; \
	port=$$($(PYTHON) scripts/free_port.py --prefer $(PORT)); \
	exec $(VPY) -m langreplay -C "$$project" ui --port "$$port"

mcp: venv ## Run the MCP server on stdio for PROJECT (for an MCP client; see docs/mcp.md)
	@exec $(VPY) -m langreplay -C '$(or $(PROJECT),$(DEMO_DIR))' mcp

dist: venv ## Build the wheel and the source archive into dist/
	@rm -rf dist
	@$(if $(UV),$(UV) pip install --quiet --python "$(VPY)" "build>=1.2" "twine>=6.1",$(VPY) -m pip install --quiet "build>=1.2" "twine>=6.1")
	@$(VPY) -m build --outdir dist
	@$(VPY) -m twine check --strict dist/*
	@ls dist

# ---- container ----------------------------------------------------------------------------------------------------
start: ## Start the web app in a container on a free port (builds the image; creates the demo project if needed)
	@$(CONTAINER) start

stop: ## Stop and remove the container (the image and the project files stay)
	@$(CONTAINER) stop

restart: ## Stop, then start again on the same port while it is free
	@$(CONTAINER) restart

status: ## Show the container, its address and its health
	@$(CONTAINER) status

logs: ## Follow the container's log
	@$(CONTAINER) logs

port: ## Print the first free port from PORT on, and why the ones before it were skipped
	@$(PYTHON) scripts/free_port.py --prefer $(PORT)

# ---- clean --------------------------------------------------------------------------------------------------------
clean: ## Remove build output and caches
	@rm -rf build dist src/*.egg-info .pytest_cache .ruff_cache
	@find . -path ./$(VENV) -prune -o -name __pycache__ -type d -prune -exec rm -rf {} +

distclean: clean ## Also stop the container and remove .venv and .run (the demo project and the port state)
	@$(CONTAINER) stop >/dev/null 2>&1 || true
	@rm -rf $(VENV) .run
