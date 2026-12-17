# PricePulse data pipeline. Linux / macOS / WSL2. On native Windows use .\make.ps1 <target> (same targets).
#   make setup | silver | silver-table T=orders | gold | gold-table T=fact_sales | test | lint | build-glue | build-lambda | clean-silver

PY    ?= python3.11
VENV  ?= .venv
BIN   := $(VENV)/bin
T     ?=

.PHONY: help setup silver silver-table gold gold-table test lint build-glue build-lambda clean-silver

help:
	@echo "make setup               create $(VENV) (Python 3.11) and install deps + dev tools"
	@echo "make silver              Bronze -> Silver for every table, checks, report"
	@echo "make silver-table T=x    one table (e.g. T=orders)"
	@echo "make gold                Silver -> Gold for every table, checks, report"
	@echo "make gold-table T=x      one Gold table (e.g. T=fact_sales)"
	@echo "make test                pytest on tests/fixtures (no full data needed)"
	@echo "make lint                ruff check"
	@echo "make build-glue          dist/pipeline.zip + Glue job scripts, self-tested"
	@echo "make build-lambda        dist/analytics_lambda.zip (analytics API), self-tested"
	@echo "make clean-silver        empty datas/silver (keeps .gitkeep)"

setup:
	@if command -v uv >/dev/null 2>&1; then \
		uv venv --python 3.11 $(VENV) && uv pip install --python $(BIN)/python -e ".[dev]"; \
	else \
		$(PY) -m venv $(VENV) && $(BIN)/python -m pip install -U pip && $(BIN)/python -m pip install -e ".[dev]"; \
	fi
	@test -f .env || cp .env.example .env
	@$(BIN)/python -c "import pyspark, sys; print('ready: Python', sys.version.split()[0], '/ PySpark', pyspark.__version__)"

silver:
	$(BIN)/python -m pipeline.silver.run --all

silver-table:
	@test -n "$(T)" || { echo "usage: make silver-table T=<table>"; exit 2; }
	$(BIN)/python -m pipeline.silver.run --table $(T)

gold:
	$(BIN)/python -m pipeline.gold.run --all

gold-table:
	@test -n "$(T)" || { echo "usage: make gold-table T=<table>"; exit 2; }
	$(BIN)/python -m pipeline.gold.run --table $(T)

test:
	$(BIN)/python -m pytest

lint:
	$(BIN)/ruff check .

build-glue:
	$(BIN)/python scripts/build_glue_zip.py

build-lambda:
	$(BIN)/python scripts/build_lambda_zip.py

clean-silver:
	find datas/silver -mindepth 1 -maxdepth 1 ! -name .gitkeep -exec rm -rf {} +
