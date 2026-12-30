"""Worker: ponowienia z wykładniczym opóźnieniem i dead-letter queue (bez RabbitMQ)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from logistics_assistant.config import Settings
from logistics_assistant.jobs.queue import new_job
from logistics_assistant.jobs.status import InMemoryJobStatusStore
from logistics_assistant.jobs.worker import Worker, decide_on_failure


def test_backoff_grows_exponentially_then_dead_letters() -> None:
    assert decide_on_failure(0, max_attempts=4, backoff_base_s=2).delay_s == 2
    assert decide_on_failure(1, max_attempts=4, backoff_base_s=2).delay_s == 4
    assert decide_on_failure(2, max_attempts=4, backoff_base_s=2).delay_s == 8
    assert decide_on_failure(3, max_attempts=4, backoff_base_s=2).action == "dead_letter"


@dataclass
class FakeMethod:
    delivery_tag: int = 1


@dataclass
class FakeChannel:
    acks: list[int] = field(default_factory=list)
    nacks: list[tuple[int, bool]] = field(default_factory=list)
    published: list[tuple[str, dict[str, Any], str | None]] = field(default_factory=list)

    def basic_ack(self, tag: int) -> None:
        self.acks.append(tag)

    def basic_nack(self, tag: int, requeue: bool = True) -> None:
        self.nacks.append((tag, requeue))

    def basic_publish(self, exchange: str, routing_key: str, body: bytes, properties: Any) -> None:
        self.published.append((routing_key, json.loads(body), properties.expiration))


def run_job(settings: Settings, handler: Any, attempt: int = 0) -> tuple[FakeChannel, dict[str, Any]]:
    statuses = InMemoryJobStatusStore()
    job = {**new_job("test"), "attempt": attempt}
    statuses.create(job)
    channel = FakeChannel()
    Worker(settings, {"test": handler}, statuses).handle(channel, FakeMethod(), None, json.dumps(job).encode())  # type: ignore[arg-type]
    status = statuses.get(job["job_id"])
    assert status is not None
    return channel, status


def test_successful_job_is_acked(settings: Settings) -> None:
    channel, status = run_job(settings, lambda payload: {"ok": True})
    assert channel.acks == [1] and channel.nacks == []
    assert status["status"] == "succeeded" and status["result"] == {"ok": True}


def test_failed_job_goes_to_retry_queue_with_ttl(settings: Settings) -> None:
    def fail(payload: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("awaria")

    channel, status = run_job(settings, fail, attempt=0)
    routing_key, body, expiration = channel.published[0]
    assert routing_key == "logistics.jobs.retry"
    assert body["attempt"] == 1
    assert expiration == str(int(settings.jobs_backoff_base_s * 1000))
    assert channel.acks == [1]
    assert status["status"] == "retrying"


def test_last_attempt_is_dead_lettered(settings: Settings) -> None:
    def fail(payload: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("awaria")

    channel, status = run_job(settings, fail, attempt=settings.jobs_max_attempts - 1)
    assert channel.published == []
    assert channel.nacks == [(1, False)]  # nack bez requeue → DLX → kolejka .dead
    assert status["status"] == "failed"
