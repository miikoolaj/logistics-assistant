"""Indeksowanie przyrostowe (`logistics ingest`): dokumenty o niezmienionym SHA-256 są pomijane."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from sqlalchemy import Engine

from logistics_assistant.config import Settings
from logistics_assistant.llm import LLM
from logistics_assistant.observability import get_logger, traced
from logistics_assistant.rag import store
from logistics_assistant.rag.chunking import chunk_document, load_documents

log = get_logger(__name__)


@dataclass
class IngestReport:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    chunks_written: int = 0
    tokens_embedded: int = 0

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def ingest_documents(settings: Settings, llm: LLM, admin_engine: Engine, docs_dir: Path | None = None,
                     force: bool = False) -> IngestReport:
    """Synchronizuje indeks RAG z katalogiem dokumentów. `force=True` przelicza wszystko."""
    docs_dir = docs_dir or settings.docs_dir
    report = IngestReport()
    with traced("rag.ingest", docs_dir=str(docs_dir), force=force):
        documents = load_documents(docs_dir)
        existing = store.get_document_hashes(admin_engine)

        to_index = []
        for doc in documents:
            if not force and existing.get(doc.doc_id) == doc.content_hash:
                report.unchanged.append(doc.doc_id)
            else:
                (report.updated if doc.doc_id in existing else report.added).append(doc.doc_id)
                to_index.append(doc)

        # Chunking wszystkich zmienionych dokumentów, potem JEDNO zbiorcze liczenie
        # embeddingów (LLMClient i tak dzieli je na paczki po kilkadziesiąt tekstów).
        chunked = [(doc, chunk_document(doc, settings.chunk_size_tokens, settings.chunk_overlap_tokens))
                   for doc in to_index]
        all_texts = [c.content for _, chunks in chunked for c in chunks]
        vectors = llm.embed(all_texts, operation="embed_documents") if all_texts else []
        report.tokens_embedded = sum(c.token_count for _, chunks in chunked for c in chunks)

        offset = 0
        for doc, chunks in chunked:
            store.upsert_document(admin_engine, doc, chunks, vectors[offset : offset + len(chunks)])
            offset += len(chunks)
            report.chunks_written += len(chunks)

        current_ids = {d.doc_id for d in documents}
        report.deleted = sorted(set(existing) - current_ids)
        store.delete_documents(admin_engine, report.deleted)

    log.info("rag_ingest_done", added=len(report.added), updated=len(report.updated),
             unchanged=len(report.unchanged), deleted=len(report.deleted),
             chunks=report.chunks_written, tokens=report.tokens_embedded)
    return report
