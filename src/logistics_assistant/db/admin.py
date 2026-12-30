"""Tworzenie schematu bazy i roli tylko do odczytu (`logistics db setup`)."""

from __future__ import annotations

from importlib.resources import files

from psycopg import sql
from sqlalchemy import Engine, make_url, text

from logistics_assistant.config import Settings
from logistics_assistant.observability import get_logger

log = get_logger(__name__)


def load_schema_sql(settings: Settings) -> str:
    """Wczytuje schema.sql i wstawia wymiar embeddingów (zależy od modelu)."""
    raw = (files("logistics_assistant.db") / "schema.sql").read_text(encoding="utf-8")
    return raw.replace("{{EMBEDDING_DIMENSIONS}}", str(settings.embedding_dimensions))


def create_schema(engine: Engine, settings: Settings) -> None:
    """Usuwa i tworzy od nowa schematy `wms` i `assistant`; `rag` zostaje (IF NOT EXISTS).

    Dzięki temu można w każdej chwili odtworzyć przykładowe dane bez ponownego
    (płatnego) liczenia embeddingów dokumentów.
    """
    with engine.begin() as conn:  # begin() = transakcja: albo wszystko, albo nic
        conn.exec_driver_sql("DROP SCHEMA IF EXISTS assistant CASCADE")
        conn.exec_driver_sql("DROP SCHEMA IF EXISTS wms CASCADE")
        conn.exec_driver_sql(load_schema_sql(settings))
    log.info("schema_created")


def ensure_readonly_role(engine: Engine, readonly_url: str) -> None:
    """Tworzy (lub aktualizuje) rolę tylko do odczytu i nadaje jej minimalne uprawnienia.

    Zasada najmniejszych uprawnień (least privilege): rola widzi wyłącznie
    widoki asystenta i bazę wiedzy, nie widzi surowych tabel `wms.*`.
    """
    url = make_url(readonly_url)
    user, password, database = url.username, url.password, url.database
    if not (user and password and database):
        raise ValueError("DATABASE_URL_READONLY musi zawierać użytkownika, hasło i nazwę bazy")

    with engine.begin() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :u"), {"u": user}).scalar()
        # DDL (CREATE ROLE, GRANT…) nie przyjmuje parametrów zapytania, więc nazwy
        # i hasło bezpiecznie "cytujemy" funkcjami psycopg.sql (ochrona przed SQL injection).
        ident, lit = sql.Identifier(user), sql.Literal(password)
        statements = [
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(ident, lit)
            if exists
            else sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(ident, lit),
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), ident),
            sql.SQL("REVOKE ALL ON SCHEMA wms FROM {}").format(ident),
            sql.SQL("GRANT USAGE ON SCHEMA assistant, rag TO {}").format(ident),
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA assistant TO {}").format(ident),
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA rag TO {}").format(ident),
            # Uprawnienia "domyślne" — obejmą też tabele/widoki utworzone w przyszłości.
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA assistant, rag GRANT SELECT ON TABLES TO {}").format(ident),
            # Ustawienia roli działają nawet przy połączeniu z innego narzędzia (np. psql).
            sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(ident),
            sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(ident),
        ]
        raw = conn.connection.driver_connection  # surowe połączenie psycopg
        assert raw is not None
        with raw.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
    log.info("readonly_role_ready", role=user)
