"""Fragmenty i embeddingi w pgvector. Zapis kontem administratora, odczyt kontem read-only."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine, text

from logistics_assistant.rag.chunking import Chunk, SourceDocument


def to_pgvector(embedding: Sequence[float]) -> str:
    """Zamienia listę liczb na tekstowy zapis wektora rozumiany przez pgvector: '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{x:.7f}" for x in embedding) + "]"


@dataclass
class StoredChunk:
    chunk_id: int
    doc_id: str
    title: str
    section: str
    content: str
    access_level: str
    warehouse: str


# Zapis (konto administratora)


def get_document_hashes(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT doc_id, content_hash FROM rag.documents"))
        return {r.doc_id: r.content_hash for r in rows}


def upsert_document(engine: Engine, doc: SourceDocument, chunks: Sequence[Chunk],
                    embeddings: Sequence[Sequence[float]]) -> None:
    """Zapisuje dokument i jego fragmenty. Stare fragmenty usuwa (w jednej transakcji).

    Transakcja gwarantuje, że wyszukiwarka nigdy nie zobaczy "pół dokumentu":
    albo stara wersja, albo nowa.
    """
    with engine.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO rag.documents (doc_id, title, doc_type, warehouse, access_level,
                                           source_path, content_hash, updated_at)
                VALUES (:doc_id, :title, :doc_type, :warehouse, :access_level, :source_path, :hash, now())
                ON CONFLICT (doc_id) DO UPDATE SET
                    title = EXCLUDED.title, doc_type = EXCLUDED.doc_type, warehouse = EXCLUDED.warehouse,
                    access_level = EXCLUDED.access_level, source_path = EXCLUDED.source_path,
                    content_hash = EXCLUDED.content_hash, updated_at = now()
            """),
            dict(doc_id=doc.doc_id, title=doc.title, doc_type=doc.doc_type, warehouse=doc.warehouse,
                 access_level=doc.access_level, source_path=doc.source_path, hash=doc.content_hash),
        )
        conn.execute(text("DELETE FROM rag.chunks WHERE doc_id = :d"), {"d": doc.doc_id})
        if chunks:
            conn.execute(
                text("""
                    INSERT INTO rag.chunks (doc_id, chunk_index, section, content, token_count, embedding)
                    VALUES (:doc_id, :chunk_index, :section, :content, :token_count, CAST(:embedding AS vector))
                """),
                [
                    dict(doc_id=c.doc_id, chunk_index=c.chunk_index, section=c.section, content=c.content,
                         token_count=c.token_count, embedding=to_pgvector(e))
                    for c, e in zip(chunks, embeddings, strict=True)
                ],
            )


def delete_documents(engine: Engine, doc_ids: Sequence[str]) -> None:
    if not doc_ids:
        return
    with engine.begin() as conn:
        # Fragmenty usuną się same dzięki ON DELETE CASCADE w kluczu obcym.
        conn.execute(text("DELETE FROM rag.documents WHERE doc_id = ANY(:ids)"), {"ids": list(doc_ids)})


# Odczyt (konto tylko do odczytu)

# Filtr metadanych: poziom dostępu użytkownika + dokumenty ogólne ('ALL') lub dla jego magazynu.
# Gdy magazyn nie jest wybrany (:wh = NULL), widać dokumenty wszystkich magazynów.
_FILTER = "d.access_level = ANY(:levels) AND (CAST(:wh AS text) IS NULL OR d.warehouse IN ('ALL', :wh))"


def corpus_version(engine: Engine) -> str:
    """Krótki "odcisk palca" bazy wiedzy — zmienia się po każdej reindeksacji.

    Używamy go, żeby wiedzieć, kiedy przebudować indeks BM25 w pamięci i kiedy
    unieważnić cache semantyczny (odpowiedzi oparte na starych dokumentach).
    """
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT md5(coalesce(string_agg(doc_id || content_hash, ',' ORDER BY doc_id), '')) AS v "
            "FROM rag.documents"
        )).one()
        return str(row.v)[:12]


def load_all_chunks(engine: Engine) -> list[StoredChunk]:
    """Wszystkie fragmenty (do zbudowania indeksu BM25 w pamięci)."""
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT c.chunk_id, c.doc_id, d.title, coalesce(c.section, '') AS section, c.content,
                   d.access_level, d.warehouse
            FROM rag.chunks c JOIN rag.documents d USING (doc_id)
            ORDER BY c.chunk_id
        """))
        return [StoredChunk(**r._mapping) for r in rows]


def vector_search(engine: Engine, embedding: Sequence[float], k: int, levels: Sequence[str],
                  warehouse: str | None) -> list[tuple[int, float]]:
    """Zwraca (chunk_id, podobieństwo) k fragmentów najbliższych zapytaniu.

    Filtr metadanych (poziom dostępu, magazyn) jest częścią zapytania — użytkownik
    nigdy nie dostanie fragmentu, do którego nie ma uprawnień.
    """
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"""
                SELECT c.chunk_id, 1 - (c.embedding <=> CAST(:emb AS vector)) AS similarity
                FROM rag.chunks c JOIN rag.documents d USING (doc_id)
                WHERE {_FILTER}
                ORDER BY c.embedding <=> CAST(:emb AS vector)
                LIMIT :k
            """),
            {"emb": to_pgvector(embedding), "k": k, "levels": list(levels), "wh": warehouse},
        )
        return [(r.chunk_id, float(r.similarity)) for r in rows]


def get_document_text(engine: Engine, doc_id: str) -> dict[str, Any] | None:
    """Pełna treść dokumentu złożona z fragmentów (dla zasobu MCP)."""
    with engine.connect() as conn:
        doc = conn.execute(
            text("SELECT doc_id, title, doc_type, warehouse, access_level FROM rag.documents WHERE doc_id = :d"),
            {"d": doc_id},
        ).mappings().first()
        if doc is None:
            return None
        chunks = conn.execute(
            text("SELECT content FROM rag.chunks WHERE doc_id = :d ORDER BY chunk_index"), {"d": doc_id}
        ).scalars().all()
        return {**doc, "chunks": list(chunks)}


def list_documents(engine: Engine) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT doc_id, title, doc_type, warehouse, access_level FROM rag.documents ORDER BY doc_id"
        )).mappings()
        return [dict(r) for r in rows]
