"""Topologia RabbitMQ i publikowanie zadań.

    logistics.jobs ──błąd──► logistics.jobs.retry ──TTL──► logistics.jobs
    logistics.jobs ──ostatnia próba (nack)──► logistics.dlx ──► logistics.jobs.dead
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pika
from pika.adapters.blocking_connection import BlockingChannel

from logistics_assistant.config import Settings

DLX_EXCHANGE = "logistics.dlx"


def queue_names(settings: Settings) -> tuple[str, str, str]:
    main = settings.jobs_queue
    return main, f"{main}.retry", f"{main}.dead"


def declare_topology(channel: BlockingChannel, settings: Settings) -> None:
    """Tworzy kolejki (operacja idempotentna — wielokrotne wywołanie niczego nie psuje)."""
    main, retry, dead = queue_names(settings)
    channel.exchange_declare(DLX_EXCHANGE, exchange_type="direct", durable=True)
    channel.queue_declare(dead, durable=True)
    channel.queue_bind(dead, DLX_EXCHANGE, routing_key=main)
    # durable=True: kolejka przetrwa restart RabbitMQ (razem z trwałymi wiadomościami).
    channel.queue_declare(main, durable=True, arguments={
        "x-dead-letter-exchange": DLX_EXCHANGE,   # odrzucone (nack) wiadomości trafią do DLX…
        "x-dead-letter-routing-key": main,        # …z tym kluczem → kolejka .dead
    })
    channel.queue_declare(retry, durable=True, arguments={
        "x-dead-letter-exchange": "",             # domyślny exchange…
        "x-dead-letter-routing-key": main,        # …kieruje "przeterminowane" wiadomości z powrotem do main
    })


def connect(settings: Settings) -> pika.BlockingConnection:
    params = pika.URLParameters(settings.rabbitmq_url)
    params.heartbeat = 60
    params.blocked_connection_timeout = 30
    return pika.BlockingConnection(params)


def new_job(job_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "job_id": uuid.uuid4().hex,
        "type": job_type,
        "payload": payload or {},
        "attempt": 0,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def publish(channel: BlockingChannel, routing_key: str, job: dict[str, Any], expiration_ms: int | None = None) -> None:
    channel.basic_publish(
        exchange="",
        routing_key=routing_key,
        body=json.dumps(job, ensure_ascii=False).encode("utf-8"),
        properties=pika.BasicProperties(
            content_type="application/json",
            delivery_mode=pika.DeliveryMode.Persistent,  # wiadomość zapisana na dysku brokera
            message_id=job["job_id"],
            expiration=str(expiration_ms) if expiration_ms is not None else None,
        ),
    )


class JobPublisher:
    """Wysyła zadania do kolejki (używane przez API)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def submit(self, job: dict[str, Any]) -> None:
        # Nowe połączenie na każde zgłoszenie: proste i odporne (zadań jest mało).
        # Przy dużym ruchu trzymalibyśmy jedno połączenie na wątek.
        connection = connect(self.settings)
        try:
            channel = connection.channel()
            declare_topology(channel, self.settings)
            channel.confirm_delivery()  # broker potwierdza przyjęcie wiadomości
            publish(channel, self.settings.jobs_queue, job)
        finally:
            connection.close()
