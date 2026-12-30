# Makefile — skróty do najczęstszych komend. Użycie: make <cel>, np. make setup
# (make help wypisze listę celów).

PY  ?= .venv/bin/python
CLI ?= .venv/bin/logistics

.PHONY: help venv install infra setup chat api worker mcp test test-unit lint typecheck check eval \
        docker-build up down logs clean

help:  ## Lista dostępnych celów
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

venv:  ## Tworzy środowisko wirtualne .venv
	python3 -m venv .venv

install:  ## Instaluje projekt z zależnościami deweloperskimi
	$(PY) -m pip install -c requirements.lock -e ".[dev]"

infra:  ## Uruchamia PostgreSQL (pgvector), Redis i RabbitMQ w Dockerze i czeka, aÅ¼ bÄdÄ gotowe
	docker compose up -d --wait postgres redis rabbitmq

setup: infra  ## Baza danych + dane przykładowe + indeks RAG
	$(CLI) setup

chat:  ## Rozmowa z asystentem w terminalu
	$(CLI) chat

api:  ## REST API + czat w przeglądarce (http://localhost:8000)
	$(CLI) api --reload

worker:  ## Worker zadań w tle
	$(CLI) worker

mcp:  ## Serwer MCP przez HTTP (http://localhost:8001/mcp)
	$(CLI) mcp --http

test:  ## Wszystkie testy (integracyjne wymagają Dockera)
	$(PY) -m pytest --cov=logistics_assistant --cov-report=term-missing

test-unit:  ## Tylko szybkie testy jednostkowe
	$(PY) -m pytest tests/unit

lint:  ## Sprawdzenie stylu i typowych błędów (ruff)
	.venv/bin/ruff check src tests

typecheck:  ## Sprawdzenie typów (mypy)
	.venv/bin/mypy

check: lint typecheck test  ## Wszystko to, co sprawdza CI

eval:  ## Ewaluacja na golden datasecie (płatne wywołania API, ok. $0.2)
	$(CLI) eval --baseline eval/baseline.json

docker-build:  ## Buduje obraz aplikacji
	docker build -t logistics-assistant:local .

up:  ## Całość w Dockerze (infrastruktura + API + worker + MCP)
	docker compose --profile app up -d --build

down:  ## Zatrzymuje wszystkie kontenery
	docker compose --profile app --profile obs down

logs:  ## Logi kontenerów aplikacji
	docker compose --profile app logs -f api worker mcp

clean:  ## Usuwa pliki tymczasowe
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov reports
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
