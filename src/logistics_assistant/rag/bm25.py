"""BM25 w pamięci: uzupełnia wyszukiwanie wektorowe, które myli kody typu E-214 i E-412.

Zamiast stemmera słowa dłuższe niż 6 liter są ucinane do 6 (kompletacja/kompletacji).
Tokeny z cyframi zostają w całości.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

_TOKEN = re.compile(r"[0-9a-ząćęłńóśźż]+(?:-[0-9a-ząćęłńóśźż]+)*")
_STOPWORDS = frozenset(
    "a aby ale albo bez by być czy dla do gdy i ich jak jaki jest jeśli już lub ma może na nie nie "
    "o od oraz po pod przez przy się są ta tak te tego ten to tu w we z za ze że co jak który która "
    "które których mi mnie my nas ich jego jej".split()
)
_STEM_LENGTH = 6


def tokenize(text: str) -> list[str]:
    """Zamienia tekst na listę "termów" do indeksu BM25."""
    terms = []
    for token in _TOKEN.findall(text.lower()):
        if token in _STOPWORDS or len(token) < 2:
            continue
        if any(ch.isdigit() for ch in token):
            terms.append(token)  # kod/numer — bez skracania (E-214 ≠ E-241)
        else:
            terms.append(token[:_STEM_LENGTH])
    return terms


class BM25Index:
    """Indeks BM25 trzymany w pamięci (wystarcza dla tysięcy fragmentów)."""

    def __init__(self, documents: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.doc_terms = [Counter(tokenize(doc)) for doc in documents]
        self.doc_len = [sum(c.values()) for c in self.doc_terms]
        self.avgdl = (sum(self.doc_len) / len(self.doc_len)) if self.doc_len else 0.0
        # Document frequency: w ilu dokumentach występuje dany term.
        df: Counter[str] = Counter()
        for counts in self.doc_terms:
            df.update(counts.keys())
        n = len(documents)
        # Wariant IDF z +1 (jak w Lucene) — zawsze dodatni, nawet dla częstych słów.
        self.idf = {term: math.log(1 + (n - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()}

    def scores(self, query: str) -> list[float]:
        """Wynik BM25 każdego dokumentu dla zapytania (0 = brak wspólnych słów)."""
        terms = tokenize(query)
        results = []
        for counts, length in zip(self.doc_terms, self.doc_len, strict=True):
            score = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if tf:
                    norm = 1 - self.b + self.b * (length / self.avgdl if self.avgdl else 0)
                    score += self.idf[term] * tf * (self.k1 + 1) / (tf + self.k1 * norm)
            results.append(score)
        return results

    def top_k(self, query: str, k: int) -> list[tuple[int, float]]:
        """Indeksy i wyniki k najlepszych dokumentów (tylko z wynikiem > 0)."""
        ranked = sorted(enumerate(self.scores(query)), key=lambda x: x[1], reverse=True)
        return [(i, s) for i, s in ranked[:k] if s > 0]
