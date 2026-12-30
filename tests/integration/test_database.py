"""Testy na prawdziwym PostgreSQL + pgvector (testcontainers): SQL, uprawnienia roli, wyszukiwanie."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from logistics_assistant.config import PROJECT_ROOT, Settings
from logistics_assistant.db.admin import create_schema, ensure_readonly_role
from logistics_assistant.db.engine import create_admin_engine, create_readonly_engine
from logistics_assistant.db.repository import WmsRepository
from logistics_assistant.db.seed import seed_database
from logistics_assistant.rag import store
from logistics_assistant.rag.ingest import ingest_documents
from logistics_assistant.rag.reranker import NoopReranker
from logistics_assistant.rag.retriever import AccessScope, HybridRetriever
from tests.conftest import FakeLLM

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def pg_settings() -> Iterator[Settings]:
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("pgvector/pgvector:pg17", username="wms_admin", password="admin_pw", dbname="wms",
                           driver="psycopg") as pg:
        host, port = pg.get_container_host_ip(), pg.get_exposed_port(5432)
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            database_url=f"postgresql+psycopg://wms_admin:admin_pw@{host}:{port}/wms",
            database_url_readonly=f"postgresql+psycopg://wms_readonly:ro_pw@{host}:{port}/wms",
            db_statement_timeout_ms=1000,
            reranker="none",
        )
        admin = create_admin_engine(settings)
        create_schema(admin, settings)
        seed_database(admin)
        ensure_readonly_role(admin, settings.database_url_readonly)
        yield settings


@pytest.fixture(scope="module")
def admin(pg_settings: Settings) -> Engine:
    return create_admin_engine(pg_settings)


@pytest.fixture(scope="module")
def readonly(pg_settings: Settings) -> Engine:
    return create_readonly_engine(pg_settings)


@pytest.fixture(scope="module")
def repo(readonly: Engine) -> WmsRepository:
    return WmsRepository(readonly)


# --- repozytorium: scenariusze z golden datasetu ---

def test_order_4471_explains_shortage(repo: WmsRepository) -> None:
    result = repo.get_order_status(4471)
    assert result["order"]["status"] == "wstrzymane"
    tv = next(line for line in result["lines"] if line["sku"] == "RTV-TV-0042")
    assert tv["qty_missing"] == 8
    assert tv["available_qty_in_warehouse"] == 0
    assert tv["blocked_locations"] == "B-03-12-2 (INWENTARYZACJA)"


def test_zone_b_occupancy(repo: WmsRepository) -> None:
    [row] = repo.get_location_occupancy("KRK1", "B")
    assert (row["total_locations"], row["blocked_locations"], row["free_locations"]) == (288, 3, 37)


def test_stock_level_and_product_search(repo: WmsRepository) -> None:
    assert repo.find_products("pralka nordis 800")[0]["sku"] == "AGD-PRL-0007"
    stock = repo.get_stock_level("AGD-PRL-0007")
    assert {r["warehouse_code"]: r["available_qty"] for r in stock["by_warehouse"]} == {"KRK1": 58, "WRO1": 16}
    assert repo.get_stock_level("XXX-YY-0000")["found"] is False


def test_find_orders_breakdown_counts_whole_set(repo: WmsRepository) -> None:
    result = repo.find_orders(status="wstrzymane", warehouse_code="KRK1", limit=5)
    assert result["total_count"] == 14 and result["returned"] == 5
    assert {r["hold_reason"]: r["orders"] for r in result["by_hold_reason"]} == {
        "BLOKADA_KREDYTOWA": 10, "WERYFIKACJA_ADRESU": 3, "BRAK_TOWARU": 1}


def test_customer_contact_data_is_not_exposed(repo: WmsRepository) -> None:
    order = repo.get_order_status(4472)["order"]
    assert "contact_person" not in order and "contact_phone" not in order


# --- bezpieczeństwo: rola tylko do odczytu ---

@pytest.mark.parametrize("sql", [
    "SELECT * FROM wms.customers",               # brak dostępu do surowych tabel
    "DELETE FROM rag.chunks",                    # brak zapisu
    "UPDATE assistant.v_orders SET status = 'x'",
    "CREATE TABLE assistant.hack (id int)",       # brak DDL
    "SELECT pg_sleep(3)",                        # limit czasu zapytania (1 s w teście)
])
def test_readonly_role_blocks_dangerous_sql(readonly: Engine, sql: str) -> None:
    with readonly.connect() as conn, pytest.raises(DBAPIError):
        conn.execute(text(sql))


# --- RAG: indeksowanie i wyszukiwanie ---

@pytest.fixture(scope="module")
def indexed(pg_settings: Settings, admin: Engine) -> FakeLLM:
    llm = FakeLLM()
    ingest_documents(pg_settings, llm, admin)
    return llm


def test_ingest_is_incremental(pg_settings: Settings, admin: Engine, indexed: FakeLLM, tmp_path: Path) -> None:
    second = ingest_documents(pg_settings, FakeLLM(), admin)
    assert second.added == [] and second.chunks_written == 0 and len(second.unchanged) >= 20

    # Zmieniamy jeden dokument → tylko on jest przeliczany.
    docs = tmp_path / "docs"
    docs.mkdir()
    for src in (PROJECT_ROOT / "data" / "procedures").glob("*.md"):
        (docs / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    target = docs / "BHP-01-wozki-widlowe.md"
    target.write_text(target.read_text(encoding="utf-8") + "\nNowe zdanie testowe.\n", encoding="utf-8")
    third = ingest_documents(pg_settings, FakeLLM(), admin, docs_dir=docs)
    assert third.updated == ["BHP-01"]
    # Przywracamy oryginał, żeby kolejne testy widziały pierwotny indeks.
    ingest_documents(pg_settings, FakeLLM(), admin)


def test_hybrid_search_respects_access_level(pg_settings: Settings, readonly: Engine, indexed: FakeLLM) -> None:
    retriever = HybridRetriever(pg_settings, indexed, readonly, NoopReranker())
    question = "nadgodziny Black Friday szczyt sezonowy"
    manager = retriever.search(question, AccessScope.for_user("kierownik"))
    operator = retriever.search(question, AccessScope.for_user("operator"))
    assert manager.chunks[0].doc_id == "POL-01"
    assert "POL-01" not in {c.doc_id for c in operator.chunks}  # dokument wewnętrzny niewidoczny


def test_bm25_finds_error_code(pg_settings: Settings, readonly: Engine, indexed: FakeLLM) -> None:
    retriever = HybridRetriever(pg_settings, indexed, readonly, NoopReranker())
    result = retriever.search("E-214", AccessScope.for_user("operator"))
    assert "INS-01" in {c.doc_id for c in result.chunks}
    assert any(c.bm25_rank is not None for c in result.chunks)


def test_corpus_version_is_short_fingerprint(readonly: Engine, indexed: FakeLLM) -> None:
    assert len(store.corpus_version(readonly)) == 12
