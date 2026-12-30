"""Dwa silniki bazy: admin (schemat, dane, indeks RAG) i readonly (narzędzia agenta, MCP)."""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import Engine, create_engine

from logistics_assistant.config import Settings, get_settings


def create_admin_engine(settings: Settings) -> Engine:
    # pool_pre_ping: przed użyciem połączenia z puli sprawdź, czy wciąż żyje
    # (np. po restarcie bazy) — zamiast dostać błąd przy pierwszym zapytaniu.
    return create_engine(settings.database_url, pool_pre_ping=True)


def create_readonly_engine(settings: Settings) -> Engine:
    # Opcje przekazywane do PostgreSQL przy każdym nowym połączeniu:
    #   statement_timeout — przerwij zapytanie dłuższe niż N ms,
    #   default_transaction_read_only — odrzuć każdą próbę zapisu,
    #   TimeZone — daty zwracane w czasie lokalnym magazynów (a nie UTC).
    options = (
        f"-c statement_timeout={settings.db_statement_timeout_ms} "
        "-c default_transaction_read_only=on "
        "-c TimeZone=Europe/Warsaw"
    )
    return create_engine(
        settings.database_url_readonly,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"options": options},
    )


@lru_cache
def get_readonly_engine() -> Engine:
    """Wspólny silnik read-only dla całego procesu (jedna pula połączeń)."""
    return create_readonly_engine(get_settings())


@lru_cache
def get_admin_engine() -> Engine:
    return create_admin_engine(get_settings())
