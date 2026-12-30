"""BM25 i Reciprocal Rank Fusion — czysta matematyka, bez bazy i bez modelu."""

import pytest

from logistics_assistant.rag.bm25 import BM25Index, tokenize
from logistics_assistant.rag.retriever import AccessScope, reciprocal_rank_fusion
from logistics_assistant.rag.store import StoredChunk


def test_tokenize_keeps_codes_and_stems_words() -> None:
    assert tokenize("Błąd E-214 w lokacji B-03-12-2") == ["błąd", "e-214", "lokacj", "b-03-12-2"]
    # różne formy tego samego słowa → ten sam term (prosty stemming przez ucięcie)
    assert tokenize("kompletacja")[0] == tokenize("kompletacji")[0] == tokenize("kompletację")[0]


def test_bm25_finds_exact_code() -> None:
    docs = [
        "Błąd E-214 oznacza lokację zablokowaną.",
        "Błąd E-412 oznacza przekroczoną nośność lokacji.",
        "Procedura kompletacji zamówień.",
    ]
    index = BM25Index(docs)
    top = index.top_k("Co znaczy E-214?", k=3)
    assert top[0][0] == 0
    # Dokument bez wspólnych słów nie jest zwracany.
    assert 2 not in [i for i, _ in top]


def test_bm25_rare_words_weigh_more() -> None:
    docs = ["magazyn magazyn regał", "magazyn inwentaryzacja", "magazyn wysyłka"]
    index = BM25Index(docs)
    scores = index.scores("magazyn inwentaryzacja")
    assert scores[1] == max(scores)


def test_rrf_combines_rankings() -> None:
    fused = reciprocal_rank_fusion([[1, 2, 3], [3, 1, 4]], k=60)
    ids = [i for i, _ in fused]
    assert ids[0] == 1           # wysoko w obu rankingach
    assert set(ids) == {1, 2, 3, 4}
    score_1 = dict(fused)[1]
    assert score_1 == pytest.approx(1 / 61 + 1 / 62)


def test_rrf_handles_empty_ranking() -> None:
    assert reciprocal_rank_fusion([[7, 8], []]) == [(7, pytest.approx(1 / 61)), (8, pytest.approx(1 / 62))]


def _chunk(level: str, warehouse: str) -> StoredChunk:
    return StoredChunk(1, "D", "T", "", "x", level, warehouse)


def test_access_scope_filters_by_role_and_warehouse() -> None:
    operator = AccessScope.for_user("operator", "KRK1")
    manager = AccessScope.for_user("kierownik")
    assert operator.allows(_chunk("public", "ALL"))
    assert operator.allows(_chunk("public", "KRK1"))
    assert not operator.allows(_chunk("public", "WRO1"))      # dokument innego magazynu
    assert not operator.allows(_chunk("internal", "ALL"))     # dokument wewnętrzny
    assert manager.allows(_chunk("internal", "WRO1"))         # kierownik bez filtra magazynu
