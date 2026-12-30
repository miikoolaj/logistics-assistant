"""Logi (structlog), ślady (OpenTelemetry) i metryki (Prometheus)."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, Histogram

from logistics_assistant.config import Settings

_logging_configured = False


def configure_logging(settings: Settings) -> None:
    """Ustawia structlog: format (konsola/JSON), poziom i pola dodawane do każdego wpisu."""
    global _logging_configured
    if _logging_configured:
        return

    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    processors: list[Any] = [
        # Dokleja pola związane z bieżącym kontekstem (np. trace_id, session_id),
        # ustawione wcześniej przez bind_contextvars(). Działa też w wątkach.
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    if settings.log_format == "json":
        processors.append(structlog.processors.JSONRenderer(ensure_ascii=False))
    else:
        processors.append(structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty()))

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(level),
        # Logi idą na stderr, żeby nie mieszały się z odpowiedziami w terminalu
        # (i nie psuły protokołu MCP w trybie stdio, który używa stdout).
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )
    # Biblioteki (httpx, pika…) logują przez standardowy moduł logging —
    # wyciszamy je do poziomu WARNING, żeby nie zalewały konsoli.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    _logging_configured = True


def get_logger(name: str) -> Any:
    """Zwraca logger structlog z polem `logger=<name>`."""
    return structlog.get_logger(name)



_tracing_configured = False


def configure_tracing(settings: Settings) -> None:
    """Włącza tracing. Jeśli podano adres OTLP (np. Jaeger), spany są tam wysyłane.

    Bez adresu spany i tak powstają — dzięki temu mamy unikalne `trace_id`
    do logów — ale nigdzie nie są eksportowane.
    """
    global _tracing_configured
    if _tracing_configured:
        return
    provider = TracerProvider(resource=Resource.create({"service.name": settings.service_name}))
    if settings.otel_exporter_otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces"
        # BatchSpanProcessor wysyła spany paczkami w tle — nie spowalnia zapytań.
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    _tracing_configured = True


tracer = trace.get_tracer("logistics_assistant")


def current_trace_id() -> str:
    """Zwraca identyfikator bieżącego śladu (32 znaki hex) albo pusty napis."""
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else ""


@contextmanager
def traced(name: str, **attributes: Any) -> Iterator[trace.Span]:
    """Skrót: otwiera span o podanej nazwie i atrybutach.

    Przykład:
        with traced("tool.get_order_status", order_number=4471):
            ...  # wszystko tutaj jest mierzone jako jeden krok śladu
    """
    with tracer.start_as_current_span(name) as span:
        for key, value in attributes.items():
            if value is not None:
                span.set_attribute(key, value if isinstance(value, int | float | bool | str) else str(value))
        yield span


def setup(settings: Settings) -> None:
    """Jedna funkcja do wywołania na starcie każdego procesu (API, CLI, worker, MCP)."""
    configure_logging(settings)
    configure_tracing(settings)


# Etykiety tylko o małej liczbie wartości: nigdy treść pytania ani session_id.

CHAT_REQUESTS = Counter(
    "logistics_chat_requests_total", "Liczba pytań do asystenta", ["intent", "status"]
)
CHAT_LATENCY = Histogram(
    "logistics_chat_latency_seconds",
    "Czas odpowiedzi na pytanie (od wejścia do odpowiedzi)",
    ["intent"],
    buckets=(0.5, 1, 2, 3, 5, 8, 13, 21, 34),
)
LLM_TOKENS = Counter("logistics_llm_tokens_total", "Zużyte tokeny", ["model", "kind"])
LLM_COST = Counter("logistics_llm_cost_usd_total", "Szacowany koszt wywołań API w USD", ["model"])
LLM_LATENCY = Histogram(
    "logistics_llm_latency_seconds", "Czas pojedynczego wywołania modelu", ["model", "operation"]
)
TOOL_CALLS = Counter("logistics_tool_calls_total", "Wywołania narzędzi agenta", ["tool", "status"])
TOOL_LATENCY = Histogram("logistics_tool_latency_seconds", "Czas wykonania narzędzia", ["tool"])
RETRIEVAL_LATENCY = Histogram("logistics_retrieval_latency_seconds", "Czas wyszukiwania RAG")
CACHE_EVENTS = Counter("logistics_semantic_cache_total", "Trafienia i chybienia cache", ["result"])
JOBS = Counter("logistics_jobs_total", "Zadania w tle", ["type", "status"])
