"""Historia rozmowy w Redisie, z wariantem w pamięci procesu, gdy Redis nie działa."""

from __future__ import annotations

import json
import threading
from collections import defaultdict
from typing import Protocol

import redis


class HistoryStore(Protocol):
    def get(self, session_id: str) -> list[dict[str, str]]: ...

    def append(self, session_id: str, messages: list[dict[str, str]]) -> None: ...

    def clear(self, session_id: str) -> None: ...


class InMemoryHistoryStore:
    def __init__(self, max_messages: int = 10) -> None:
        self.max_messages = max_messages
        self._data: dict[str, list[dict[str, str]]] = defaultdict(list)
        self._lock = threading.Lock()

    def get(self, session_id: str) -> list[dict[str, str]]:
        with self._lock:
            return list(self._data[session_id][-self.max_messages :])

    def append(self, session_id: str, messages: list[dict[str, str]]) -> None:
        with self._lock:
            self._data[session_id].extend(messages)
            self._data[session_id] = self._data[session_id][-self.max_messages :]

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._data.pop(session_id, None)


class RedisHistoryStore:
    """Historia jako lista Redis: RPUSH dopisuje, LTRIM przycina, EXPIRE ustawia czas życia."""

    def __init__(self, client: redis.Redis, max_messages: int = 10, ttl_s: int = 3600) -> None:
        self.r = client
        self.max_messages = max_messages
        self.ttl_s = ttl_s

    @staticmethod
    def _key(session_id: str) -> str:
        return f"chat:history:{session_id}"

    def get(self, session_id: str) -> list[dict[str, str]]:
        raw = self.r.lrange(self._key(session_id), -self.max_messages, -1)
        return [json.loads(item) for item in raw]

    def append(self, session_id: str, messages: list[dict[str, str]]) -> None:
        key = self._key(session_id)
        # pipeline = kilka komend wysłanych naraz (jedna podróż sieciowa, wykonane atomowo)
        pipe = self.r.pipeline()
        pipe.rpush(key, *[json.dumps(m, ensure_ascii=False) for m in messages])
        pipe.ltrim(key, -self.max_messages, -1)
        pipe.expire(key, self.ttl_s)
        pipe.execute()

    def clear(self, session_id: str) -> None:
        self.r.delete(self._key(session_id))
