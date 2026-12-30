"""Wyszukiwanie hybrydowe: pgvector i BM25, łączenie rankingów (RRF), potem reranker."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import Engine

from logistics_assistant.config import Settings
from logistics_assistant.llm import LLM
from logistics_assistant.observability import RETRIEVAL_LATENCY, get_logger, traced
from logistics_assistant.rag import store
from logistics_assistant.rag.bm25 import BM25Index
from logistics_assistant.rag.reranker import Reranker

log = get_logger(__name__)

UserRole = Literal["operator", "kierownik"]


@dataclass(frozen=True)
class AccessScope:
    """Co użytkownik może zobaczyć w bazie wiedzy (filtrowanie po metadanych)."""

    levels: tuple[str, ...]
    warehouse: str | None  # None = dokumenty wszystkich magazynów

    @classmethod
    def for_user(cls, role: UserRole, warehouse: str | None = None) -> AccessScope:
        # Operator widzi dokumenty publiczne; kierownik także wewnętrzne
        # (np. politykę RODO, zasady nadgodzin).
        levels = ("public", "internal") if role == "kierownik" else ("public",)
        return cls(levels=levels, warehouse=warehouse)

    def allows(self, chunk: store.StoredChunk) -> bool:
        return chunk.access_level in self.levels and (
            self.warehouse is None or chunk.warehouse in ("ALL", self.warehouse)
        )

    def cache_key(self) -> str:
        return f"{'+'.join(self.levels)}:{self.warehouse or 'ALL'}"


@dataclass
class RetrievedChunk:
    chunk_id: int
    doc_id: str
    title: str
    section: str
    content: str
    vector_rank: int | None = None
    bm25_rank: int | None = None
    rrf_score: float = 0.0
    rerank_score: int | None = None

    @property
    def body(self) -> str:
        """Treść bez nagłówka kontekstowego (nagłówek dodaje szablon promptu)."""
        _, _, rest = self.content.partition("\n\n")
        return rest or self.content


@dataclass
class RetrievalResult:
    chunks: list[RetrievedChunk]
    query_embedding: list[float]
    corpus_version: str
    candidates: int = 0
    debug: dict[str, object] = field(default_factory=dict)


def reciprocal_rank_fusion(rankings: Sequence[Sequence[int]], k: int = 60) -> list[tuple[int, float]]:
    """Łączy kilka rankingów (listy ID od najlepszego) w jeden. Zwraca (id, wynik) malejąco."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for position, item_id in enumerate(ranking, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + position)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


class HybridRetriever:
    def __init__(self, settings: Settings, llm: LLM, engine: Engine, reranker: Reranker) -> None:
        self.settings = settings
        self.llm = llm
        self.engine = engine  # połączenie tylko do odczytu
        self.reranker = reranker
        # Indeks BM25 w pamięci + wersja korpusu, dla której go zbudowano.
        self._lock = threading.Lock()
        self._version: str | None = None
        self._chunks: list[store.StoredChunk] = []
        self._by_id: dict[int, store.StoredChunk] = {}
        self._bm25: BM25Index | None = None

    # --- indeks BM25 ---
    def corpus_version(self) -> str:
        """Aktualna wersja bazy wiedzy; przy zmianie przebudowuje indeks BM25."""
        version = store.corpus_version(self.engine)
        if version != self._version:
            with self._lock:
                if version != self._version:  # sprawdzamy ponownie już pod blokadą
                    chunks = store.load_all_chunks(self.engine)
                    self._chunks = chunks
                    self._by_id = {c.chunk_id: c for c in chunks}
                    self._bm25 = BM25Index([c.content for c in chunks])
                    self._version = version
                    log.info("bm25_index_built", chunks=len(chunks), corpus_version=version)
        return version

    # --- wyszukiwanie ---
    def search(self, query: str, scope: AccessScope, top_k: int | None = None,
               query_embedding: list[float] | None = None) -> RetrievalResult:
        s = self.settings
        top_k = top_k or s.retrieval_top_k
        with traced("rag.retrieve", query=query[:200]) as span, RETRIEVAL_LATENCY.time():
            version = self.corpus_version()
            if query_embedding is None:
                query_embedding = self.llm.embed([query], operation="embed_query")[0]

            # 1) wyszukiwanie wektorowe (filtr metadanych w SQL)
            with traced("rag.vector_search"):
                vector_hits = store.vector_search(self.engine, query_embedding, s.retrieval_candidates,
                                                  scope.levels, scope.warehouse)
            vector_ranking = [cid for cid, _ in vector_hits if cid in self._by_id]

            # 2) BM25 (filtr metadanych po stronie Pythona)
            with traced("rag.bm25_search"):
                bm25_ranking: list[int] = []
                if self._bm25 is not None:
                    for idx, _score in self._bm25.top_k(query, len(self._chunks)):
                        chunk = self._chunks[idx]
                        if scope.allows(chunk):
                            bm25_ranking.append(chunk.chunk_id)
                        if len(bm25_ranking) >= s.retrieval_candidates:
                            break

            # 3) fuzja rankingów
            fused = reciprocal_rank_fusion([vector_ranking, bm25_ranking], k=s.rrf_k)[: s.rerank_candidates]
            vrank = {cid: i for i, cid in enumerate(vector_ranking, start=1)}
            brank = {cid: i for i, cid in enumerate(bm25_ranking, start=1)}
            candidates = []
            for cid, score in fused:
                c = self._by_id[cid]
                candidates.append(RetrievedChunk(
                    chunk_id=cid, doc_id=c.doc_id, title=c.title, section=c.section, content=c.content,
                    vector_rank=vrank.get(cid), bm25_rank=brank.get(cid), rrf_score=round(score, 5),
                ))

            # 4) reranking — dokładniejsza ocena par (pytanie, fragment)
            ranked = self.reranker.rerank(query, candidates)[:top_k]

            span.set_attribute("rag.candidates", len(candidates))
            span.set_attribute("rag.returned", len(ranked))
            log.info("rag_retrieval", query=query[:120], vector_hits=len(vector_ranking),
                     bm25_hits=len(bm25_ranking), candidates=len(candidates),
                     returned=[f"{c.doc_id}#{c.chunk_id}" for c in ranked])
        return RetrievalResult(chunks=ranked, query_embedding=query_embedding, corpus_version=version,
                               candidates=len(candidates))
