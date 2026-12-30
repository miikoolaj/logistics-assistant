"""Worker zadań w tle (`logistics worker`).

Potwierdza wiadomość dopiero po wykonaniu, więc zadanie może wykonać się dwa razy
i musi być idempotentne. Reindeksacja jest, bo porównuje skróty dokumentów.
"""

from __future__ import annotations

import json
import signal
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pika.adapters.blocking_connection import BlockingChannel
from pika.spec import Basic, BasicProperties

from logistics_assistant.config import Settings
from logistics_assistant.jobs.queue import connect, declare_topology, publish, queue_names
from logistics_assistant.jobs.status import JobStatusStore
from logistics_assistant.observability import JOBS, get_logger, traced

log = get_logger(__name__)

JobHandler = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class FailureDecision:
    action: Literal["retry", "dead_letter"]
    next_attempt: int
    delay_s: float = 0.0


def decide_on_failure(attempt: int, max_attempts: int, backoff_base_s: float) -> FailureDecision:
    """Co zrobić z zadaniem, które się nie udało? (czysta funkcja — łatwa do przetestowania)

    attempt — numer próby, która właśnie zawiodła (0 = pierwsza).
    Opóźnienie rośnie wykładniczo: base · 2^attempt → 2 s, 4 s, 8 s…
    """
    next_attempt = attempt + 1
    if next_attempt >= max_attempts:
        return FailureDecision("dead_letter", next_attempt)
    return FailureDecision("retry", next_attempt, backoff_base_s * (2 ** attempt))


class Worker:
    def __init__(self, settings: Settings, handlers: dict[str, JobHandler], statuses: JobStatusStore) -> None:
        self.settings = settings
        self.handlers = handlers
        self.statuses = statuses
        self._channel: BlockingChannel | None = None

    def handle(self, channel: BlockingChannel, method: Basic.Deliver, _props: BasicProperties, body: bytes) -> None:
        job = json.loads(body)
        job_id, job_type, attempt = job["job_id"], job["type"], int(job.get("attempt", 0))
        _, retry_queue, _ = queue_names(self.settings)
        log.info("job_started", job_id=job_id, type=job_type, attempt=attempt)
        self.statuses.update(job_id, status="running", attempt=attempt + 1)

        with traced(f"job.{job_type}", job_id=job_id, attempt=attempt):
            try:
                handler = self.handlers.get(job_type)
                if handler is None:
                    raise ValueError(f"Nieznany typ zadania: {job_type}")
                result = handler(job.get("payload", {}))
            except Exception as exc:
                decision = decide_on_failure(attempt, self.settings.jobs_max_attempts,
                                             self.settings.jobs_backoff_base_s)
                error = f"{type(exc).__name__}: {exc}"
                if decision.action == "retry":
                    # Kopia zadania z licznikiem prób trafia do kolejki retry z TTL = opóźnienie.
                    publish(channel, retry_queue, {**job, "attempt": decision.next_attempt},
                            expiration_ms=int(decision.delay_s * 1000))
                    channel.basic_ack(method.delivery_tag)
                    self.statuses.update(job_id, status="retrying", error=error, next_retry_in_s=decision.delay_s)
                    JOBS.labels(job_type, "retry").inc()
                    log.warning("job_retry", job_id=job_id, error=error, delay_s=decision.delay_s)
                else:
                    # nack bez requeue → RabbitMQ przenosi wiadomość do DLQ (przez DLX).
                    channel.basic_nack(method.delivery_tag, requeue=False)
                    self.statuses.update(job_id, status="failed", error=error, next_retry_in_s="brak (DLQ)")
                    JOBS.labels(job_type, "failed").inc()
                    log.error("job_dead_lettered", job_id=job_id, error=error, attempts=decision.next_attempt)
                return

        channel.basic_ack(method.delivery_tag)
        self.statuses.update(job_id, status="succeeded", result=result)
        JOBS.labels(job_type, "succeeded").inc()
        log.info("job_succeeded", job_id=job_id, type=job_type)

    def run(self) -> None:
        connection = connect(self.settings)
        channel = connection.channel()
        declare_topology(channel, self.settings)
        channel.basic_qos(prefetch_count=1)
        channel.basic_consume(queue=self.settings.jobs_queue, on_message_callback=self.handle)
        self._channel = channel

        # Łagodne zamknięcie na SIGTERM (np. przy wdrożeniu nowej wersji w Kubernetesie):
        # kończymy bieżące zadanie i dopiero wtedy wychodzimy.
        def stop(*_: Any) -> None:
            log.info("worker_stopping")
            connection.add_callback_threadsafe(channel.stop_consuming)

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        log.info("worker_started", queue=self.settings.jobs_queue, handlers=sorted(self.handlers))
        try:
            channel.start_consuming()
        finally:
            if connection.is_open:
                connection.close()
