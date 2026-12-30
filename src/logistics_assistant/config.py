"""Ustawienia aplikacji ze zmiennych środowiskowych lub `.env` (wzór: `.env.example`)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Katalog główny repozytorium (…/logistics-assistant).
# W obrazie Dockera paczka jest zainstalowana w site-packages, więc katalog
# wskazujemy zmienną LOGISTICS_PROJECT_ROOT (patrz Dockerfile).
PROJECT_ROOT = Path(os.environ.get("LOGISTICS_PROJECT_ROOT") or Path(__file__).resolve().parents[2])


class Settings(BaseSettings):
    """Ustawienia aplikacji; każde pole można nadpisać zmienną środowiskową.

    Nazwa zmiennej = nazwa pola WIELKIMI literami, np. pole `router_model`
    ustawisz przez `ROUTER_MODEL=gpt-5.4-mini`.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",  # nieznane zmienne w .env nie powodują błędu
    )

    # --- OpenAI ---
    openai_api_key: SecretStr = Field(default=SecretStr(""))
    router_model: str = "gpt-5.6-luna"
    # Agent dla prostych pytań (jedno narzędzie, jedna odpowiedź).
    agent_model_simple: str = "gpt-5.6-luna"
    # Agent dla złożonych pytań (kilka kroków, wnioskowanie).
    agent_model_complex: str = "gpt-5.6-terra"
    # Model generujący odpowiedź z dokumentów (RAG) i reranker.
    rag_model: str = "gpt-5.6-luna"
    reranker_model: str = "gpt-5.6-luna"
    # Model-sędzia w ewaluacji (LLM-as-a-judge). Lepiej, żeby był mocniejszy
    # od ocenianego modelu.
    judge_model: str = "gpt-5.6-terra"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    # Maksymalny czas oczekiwania na odpowiedź API (sekundy) i liczba ponowień
    # przy błędach sieci / limitach (SDK OpenAI robi to z wykładniczym opóźnieniem).
    llm_timeout_s: float = 60.0
    llm_max_retries: int = 3

    # --- Bazy danych i infrastruktura ---
    # Konto administratora: tworzy schemat, ładuje dane, zapisuje indeks RAG.
    database_url: str = "postgresql+psycopg://wms_admin:wms_admin_pass@localhost:5432/wms"
    # Konto tylko do odczytu: z niego korzystają narzędzia agenta i serwer MCP.
    # Login i hasło z tego adresu są używane przy tworzeniu roli (`logistics db setup`).
    database_url_readonly: str = (
        "postgresql+psycopg://wms_readonly:wms_readonly_pass@localhost:5432/wms"
    )
    redis_url: str = "redis://localhost:6379/0"
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/%2F"

    # --- Agent ---
    agent_max_steps: int = 5          # maks. liczba "rund" model ↔ narzędzia
    tool_timeout_s: float = 10.0      # limit czasu jednego wywołania narzędzia
    db_statement_timeout_ms: int = 5000  # limit czasu pojedynczego zapytania SQL
    history_max_messages: int = 10    # ile ostatnich wiadomości rozmowy pamiętamy
    history_ttl_s: int = 3600         # po godzinie bez aktywności historia znika

    # --- RAG ---
    docs_dir: Path = PROJECT_ROOT / "data" / "procedures"
    chunk_size_tokens: int = 350      # docelowa długość fragmentu (chunka)
    chunk_overlap_tokens: int = 60    # zakładka między kolejnymi fragmentami
    retrieval_candidates: int = 30    # ilu kandydatów bierzemy z każdej wyszukiwarki
    rerank_candidates: int = 12       # ilu najlepszych po RRF trafia do rerankera
    retrieval_top_k: int = 5          # ile fragmentów ostatecznie trafia do promptu
    rrf_k: int = 60                   # stała w Reciprocal Rank Fusion (wartość z literatury)
    reranker: Literal["llm", "none"] = "llm"

    # --- Cache semantyczny ---
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: float = 0.92  # min. podobieństwo kosinusowe pytań (patrz cache.py)
    semantic_cache_ttl_s: int = 24 * 3600
    semantic_cache_max_entries: int = 1000

    # --- Kolejka zadań ---
    jobs_queue: str = "logistics.jobs"
    jobs_max_attempts: int = 3        # po tylu nieudanych próbach zadanie trafia do DLQ
    jobs_backoff_base_s: float = 2.0  # opóźnienia ponowień: 2 s, 4 s, 8 s…

    # --- MCP ---
    # Token wymagany przez serwer MCP w trybie HTTP (nagłówek Authorization: Bearer …).
    mcp_auth_token: SecretStr = Field(default=SecretStr("zmien-mnie-na-losowy-token"))
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8001
    # Z jakimi uprawnieniami klienci MCP przeszukują dokumentację (operator = tylko publiczne).
    mcp_access_role: Literal["operator", "kierownik"] = "operator"

    # --- Obserwowalność ---
    log_level: str = "INFO"
    # "console" — czytelne kolorowe logi dla człowieka, "json" — dla systemów logów.
    log_format: Literal["console", "json"] = "console"
    # Jeśli ustawione (np. http://localhost:4318), spany OpenTelemetry trafią do Jaegera.
    otel_exporter_otlp_endpoint: str | None = None
    service_name: str = "logistics-assistant"
    # Dzienny budżet na API (USD) — po przekroczeniu w logach pojawia się ostrzeżenie.
    daily_budget_usd: float = 5.0


@lru_cache
def get_settings() -> Settings:
    """Zwraca ustawienia (wczytywane raz)."""
    return Settings()
