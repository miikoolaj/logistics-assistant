"""Reranking kandydatów jednym wywołaniem małego LLM. Interfejs `Reranker` pozwala podstawić cross-encoder."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol

from pydantic import BaseModel, Field

from logistics_assistant.llm import LLM
from logistics_assistant.observability import get_logger
from logistics_assistant.prompts import render

if TYPE_CHECKING:
    from logistics_assistant.rag.retriever import RetrievedChunk

log = get_logger(__name__)


class Reranker(Protocol):
    def rerank(self, query: str, candidates: Sequence[RetrievedChunk]) -> list[RetrievedChunk]: ...


class NoopReranker:
    """Brak rerankingu — zostaje kolejność z RRF (przydatne do porównań w ewaluacji)."""

    def rerank(self, query: str, candidates: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        return list(candidates)


class ChunkScore(BaseModel):
    id: int = Field(description="Identyfikator fragmentu z listy")
    relevance: int = Field(ge=0, le=3, description="Trafność 0–3")


class RerankScores(BaseModel):
    scores: list[ChunkScore]


class LLMReranker:
    MAX_CHARS = 1200  # ile znaków fragmentu pokazujemy rerankerowi (oszczędność tokenów)

    def __init__(self, llm: LLM, model: str) -> None:
        self.llm = llm
        self.model = model

    def rerank(self, query: str, candidates: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        if len(candidates) <= 1:
            return list(candidates)
        prompt = render(
            "reranker.j2",
            question=query,
            candidates=[
                {"id": i, "doc_id": c.doc_id, "title": c.title, "section": c.section,
                 "text": c.body[: self.MAX_CHARS]}
                for i, c in enumerate(candidates)
            ],
        )
        try:
            response = self.llm.parse(model=self.model, messages=[{"role": "user", "content": prompt}],
                                      response_format=RerankScores, operation="rerank")
            parsed: RerankScores | None = response.choices[0].message.parsed
        except Exception as exc:  # reranker jest "miłym dodatkiem" — awaria nie może zepsuć odpowiedzi
            log.warning("rerank_failed", error=str(exc))
            return list(candidates)
        if parsed is None:
            return list(candidates)

        scores = {s.id: s.relevance for s in parsed.scores if 0 <= s.id < len(candidates)}
        ranked = []
        for i, chunk in enumerate(candidates):
            chunk.rerank_score = scores.get(i, 0)
            ranked.append((chunk.rerank_score, -i, chunk))  # remis → zostaje kolejność z RRF
        ranked.sort(key=lambda t: (t[0], t[1]), reverse=True)
        # Fragmenty ocenione na 0 (nieistotne) odrzucamy — lepiej dać modelowi mniej
        # kontekstu niż kontekst mylący. Jeśli nic nie zostanie, model powie "nie wiem".
        return [chunk for score, _, chunk in ranked if score > 0]
