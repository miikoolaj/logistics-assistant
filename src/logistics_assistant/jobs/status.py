"""Statusy zadań w Redisie: queued → running → succeeded | retrying | failed."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from typing import Any, Protocol

import redis

JOB_TTL_S = 7 * 24 * 3600  # statusy trzymamy tydzień


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class JobStatusStore(Protocol):
    def create(self, job: dict[str, Any]) -> None: ...

    def update(self, job_id: str, **fields: Any) -> None: ...

    def get(self, job_id: str) -> dict[str, Any] | None: ...


class RedisJobStatusStore:
    def __init__(self, client: redis.Redis) -> None:
        self.r = client

    @staticmethod
    def _key(job_id: str) -> str:
        return f"job:{job_id}"

    def create(self, job: dict[str, Any]) -> None:
        key = self._key(job["job_id"])
        self.r.hset(key, mapping={"job_id": job["job_id"], "type": job["type"], "status": "queued",
                                  "attempt": 0, "created_at": job["created_at"], "updated_at": _now()})
        self.r.expire(key, JOB_TTL_S)

    def update(self, job_id: str, **fields: Any) -> None:
        # Słowniki/listy zapisujemy jako JSON (hash w Redisie przechowuje tylko napisy).
        mapping: dict[Any, Any] = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, dict | list) else str(v)
                   for k, v in fields.items() if v is not None}
        mapping["updated_at"] = _now()
        self.r.hset(self._key(job_id), mapping=mapping)
        self.r.expire(self._key(job_id), JOB_TTL_S)

    def get(self, job_id: str) -> dict[str, Any] | None:
        data: dict[str, Any] = self.r.hgetall(self._key(job_id))  # type: ignore[assignment]
        if not data:
            return None
        if "result" in data:
            data["result"] = json.loads(data["result"])
        data["attempt"] = int(data.get("attempt", 0))
        return data


class InMemoryJobStatusStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def create(self, job: dict[str, Any]) -> None:
        with self._lock:
            self._data[job["job_id"]] = {"job_id": job["job_id"], "type": job["type"], "status": "queued",
                                         "attempt": 0, "created_at": job["created_at"], "updated_at": _now()}

    def update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            self._data.setdefault(job_id, {"job_id": job_id}).update(
                {k: v for k, v in fields.items() if v is not None}, updated_at=_now())

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._data.get(job_id)
            return dict(item) if item else None
