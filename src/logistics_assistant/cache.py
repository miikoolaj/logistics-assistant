"""Cache semantyczny odpowiedzi na pytania o procedury.

Samo podobieństwo embeddingów nie wystarcza: pytania o błędy E-214 i E-412 mają
podobieństwo 0,947, czyli wyższe niż parafraza pytania o E-214 (0,760). Dlatego
oprócz progu wymagane są identyczne identyfikatory (tokeny z cyframi).

Odpowiedzi oparte na danych WMS nie trafiają do cache, bo szybko się dezaktualizują.
Klucz zawiera wersję bazy wiedzy i uprawnienia użytkownika.
"""

from __future__ import annotations

import base64
import json
import threading
from typing import Any, Protocol

import numpy as np
import redis

from logistics_assistant.observability import CACHE_EVENTS, get_logger
from logistics_assistant.rag.bm25 import tokenize

log = get_logger(__name__)


def identifiers(question: str) -> list[str]:
    """Kody i numery z pytania (tokeny zawierające cyfry), np. ['e-214'] albo ['4471']."""
    return sorted({t for t in tokenize(question) if any(ch.isdigit() for ch in t)})


def _encode(vec: list[float]) -> str:
    return base64.b64encode(np.asarray(vec, dtype=np.float32).tobytes()).decode()


def _decode(data: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(data), dtype=np.float32)


def _best_match(query: list[float], ids: list[str], entries: list[dict[str, Any]],
                threshold: float) -> tuple[dict | None, float]:
    """Najbardziej podobny wpis (podobieństwo kosinusowe) powyżej progu, z tymi samymi identyfikatorami."""
    entries = [e for e in entries if e.get("ids", []) == ids]
    if not entries:
        return None, 0.0
    q = np.asarray(query, dtype=np.float32)
    matrix = np.stack([_decode(e["embedding"]) for e in entries])
    # cos(a, b) = a·b / (|a|·|b|) — dla wszystkich wpisów naraz (mnożenie macierzy)
    sims = matrix @ q / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(q) + 1e-9)
    best = int(np.argmax(sims))
    score = float(sims[best])
    return (entries[best], score) if score >= threshold else (None, score)


class SemanticCache(Protocol):
    def lookup(self, namespace: str, embedding: list[float], question: str) -> dict[str, Any] | None: ...

    def store(self, namespace: str, embedding: list[float], question: str, payload: dict[str, Any]) -> None: ...


class NullCache:
    """Cache wyłączony (SEMANTIC_CACHE_ENABLED=false)."""

    def lookup(self, namespace: str, embedding: list[float], question: str) -> dict[str, Any] | None:
        return None

    def store(self, namespace: str, embedding: list[float], question: str, payload: dict[str, Any]) -> None:
        return None


class InMemorySemanticCache:
    def __init__(self, threshold: float = 0.95, max_entries: int = 1000) -> None:
        self.threshold = threshold
        self.max_entries = max_entries
        self._data: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def lookup(self, namespace: str, embedding: list[float], question: str) -> dict[str, Any] | None:
        with self._lock:
            entries = list(self._data.get(namespace, []))
        entry, score = _best_match(embedding, identifiers(question), entries, self.threshold)
        CACHE_EVENTS.labels("hit" if entry else "miss").inc()
        return {**entry["payload"], "cache_similarity": round(score, 4),
                "cached_question": entry["question"]} if entry else None

    def store(self, namespace: str, embedding: list[float], question: str, payload: dict[str, Any]) -> None:
        with self._lock:
            entries = self._data.setdefault(namespace, [])
            entries.append({"embedding": _encode(embedding), "ids": identifiers(question), "question": question,
                            "payload": payload})
            del entries[: -self.max_entries]


class RedisSemanticCache:
    def __init__(self, client: redis.Redis, threshold: float = 0.95, ttl_s: int = 86400,
                 max_entries: int = 1000) -> None:
        self.r = client
        self.threshold = threshold
        self.ttl_s = ttl_s
        self.max_entries = max_entries

    @staticmethod
    def _key(namespace: str) -> str:
        return f"semcache:{namespace}"

    def lookup(self, namespace: str, embedding: list[float], question: str) -> dict[str, Any] | None:
        try:
            raw = self.r.lrange(self._key(namespace), 0, -1)
        except redis.RedisError as exc:  # awaria cache nie może zablokować odpowiedzi
            log.warning("semantic_cache_unavailable", error=str(exc))
            return None
        entries = [json.loads(x) for x in raw]
        entry, score = _best_match(embedding, identifiers(question), entries, self.threshold)
        CACHE_EVENTS.labels("hit" if entry else "miss").inc()
        log.info("semantic_cache_lookup", hit=entry is not None, best_similarity=round(score, 4))
        return {**entry["payload"], "cache_similarity": round(score, 4),
                "cached_question": entry["question"]} if entry else None

    def store(self, namespace: str, embedding: list[float], question: str, payload: dict[str, Any]) -> None:
        key = self._key(namespace)
        item = json.dumps({"embedding": _encode(embedding), "ids": identifiers(question), "question": question,
                           "payload": payload}, ensure_ascii=False)
        try:
            pipe = self.r.pipeline()
            pipe.lpush(key, item)                      # najnowsze na początku
            pipe.ltrim(key, 0, self.max_entries - 1)   # limit liczby wpisów
            pipe.expire(key, self.ttl_s)               # cały namespace wygasa po TTL
            pipe.execute()
        except redis.RedisError as exc:
            log.warning("semantic_cache_store_failed", error=str(exc))
