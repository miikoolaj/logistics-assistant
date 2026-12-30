"""Klient OpenAI. Jedyne miejsce, przez które przechodzą wywołania API,
więc tu liczone są tokeny, koszt i czas (`UsageTracker`, metryki, spany).
"""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

import openai
from pydantic import BaseModel

from logistics_assistant.config import Settings
from logistics_assistant.observability import LLM_COST, LLM_LATENCY, LLM_TOKENS, get_logger, traced

log = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

# Cennik (USD za 1 mln tokenów): (wejście, wejście z cache, wyjście).
# Stan na październik 2026, źródło: https://openai.com/api/pricing
# Tylko do szacunków, nie do rozliczeń.
PRICING_USD_PER_1M: dict[str, tuple[float, float, float]] = {
    "gpt-5.6-luna": (0.20, 0.02, 1.20),
    "gpt-5.6-terra": (2.00, 0.20, 12.00),
    "gpt-5.6-sol": (5.00, 0.50, 30.00),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "gpt-5.4-nano": (0.20, 0.02, 1.25),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "text-embedding-3-small": (0.02, 0.02, 0.0),
    "text-embedding-3-large": (0.13, 0.13, 0.0),
}


def estimate_cost_usd(model: str, prompt_tokens: int, cached_tokens: int, completion_tokens: int) -> float:
    """Liczy szacunkowy koszt wywołania. Nieznany model → 0."""
    # Nazwy z datą (np. gpt-5.4-mini-2026-03-17) mapujemy na nazwę bazową.
    price = PRICING_USD_PER_1M.get(model) or next(
        (p for name, p in PRICING_USD_PER_1M.items() if model.startswith(name)), None
    )
    if price is None:
        return 0.0
    input_price, cached_price, output_price = price
    uncached = max(prompt_tokens - cached_tokens, 0)
    return (uncached * input_price + cached_tokens * cached_price + completion_tokens * output_price) / 1_000_000




@dataclass
class LLMCallRecord:
    """Jedno wywołanie modelu — trafia do odpowiedzi API i do raportu ewaluacji."""

    model: str
    operation: str  # np. "router", "agent", "rerank", "embed"
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: int


@dataclass
class UsageTracker:
    """Sumuje tokeny i koszt wszystkich wywołań w ramach jednego pytania.

    Jest bezpieczny wątkowo (lock), bo narzędzia agenta wykonują się w osobnych
    wątkach (żeby móc je przerwać po timeoucie), a też mogą wołać model.
    """

    calls: list[LLMCallRecord] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, record: LLMCallRecord) -> None:
        with self._lock:
            self.calls.append(record)

    @property
    def total_cost_usd(self) -> float:
        return sum(c.cost_usd for c in self.calls)

    @property
    def total_tokens(self) -> int:
        return sum(c.prompt_tokens + c.completion_tokens for c in self.calls)

    def summary(self) -> dict[str, Any]:
        return {
            "llm_calls": len(self.calls),
            "prompt_tokens": sum(c.prompt_tokens for c in self.calls),
            "cached_tokens": sum(c.cached_tokens for c in self.calls),
            "completion_tokens": sum(c.completion_tokens for c in self.calls),
            "cost_usd": round(self.total_cost_usd, 6),
        }


# Licznik per pytanie, także przy równoległych żądaniach.
current_usage: contextvars.ContextVar[UsageTracker | None] = contextvars.ContextVar(
    "current_usage", default=None
)




class LLM(Protocol):
    def parse(
        self,
        *,
        model: str,
        messages: Sequence[dict[str, Any]],
        response_format: type[T],
        operation: str,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        reasoning_effort: str | None = "none",
        max_completion_tokens: int | None = None,
        prompt_cache_key: str | None = None,
    ) -> Any: ...

    def embed(self, texts: Sequence[str], *, operation: str = "embed") -> list[list[float]]: ...


def _supports_reasoning_effort(model: str) -> bool:
    """Starsze modele (gpt-4o, gpt-4.1) nie znają parametru reasoning_effort i zwracają błąd 400."""
    return not model.startswith(("gpt-4", "chatgpt-4"))


class LLMClient:
    """Prawdziwy klient OpenAI z pomiarami."""

    EMBED_BATCH = 96

    def __init__(self, settings: Settings, client: openai.OpenAI | None = None) -> None:
        self.settings = settings
        self._client = client or openai.OpenAI(
            api_key=settings.openai_api_key.get_secret_value() or None,
            timeout=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
        )

    # --- czat ze structured output (i opcjonalnie narzędziami) ---
    def parse(
        self,
        *,
        model: str,
        messages: Sequence[dict[str, Any]],
        response_format: type[T],
        operation: str,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        reasoning_effort: str | None = "none",
        max_completion_tokens: int | None = None,
        prompt_cache_key: str | None = None,
    ) -> Any:
        """Woła Chat Completions i zwraca odpowiedź z polem `.parsed` (obiekt Pydantic).

        Jeśli podasz `tools`, model może zamiast odpowiedzi poprosić o wywołanie
        narzędzi — wtedy `.choices[0].message.tool_calls` nie jest puste, a
        `.parsed` jest None.

        `reasoning_effort="none"` — modele z rodziny GPT-5.x "myślą" przed
        odpowiedzią (płatne tokeny rozumowania). Przy prostych zadaniach i przy
        narzędziach w Chat Completions wyłączamy to: jest szybciej i taniej
        (a dla gpt-5.6 narzędzia w tym API działają tylko z effort="none").
        """
        kwargs: dict[str, Any] = {}
        if tools:
            kwargs["tools"] = list(tools)
            if tool_choice:
                # "none" = model NIE może wołać narzędzi (musi odpowiedzieć), "required" = musi.
                kwargs["tool_choice"] = tool_choice
        if reasoning_effort is not None and _supports_reasoning_effort(model):
            kwargs["reasoning_effort"] = reasoning_effort
        if max_completion_tokens:
            kwargs["max_completion_tokens"] = max_completion_tokens
        if prompt_cache_key:
            # Podpowiedź dla OpenAI, które żądania mają wspólny początek promptu.
            kwargs["prompt_cache_key"] = prompt_cache_key

        with traced(f"llm.{operation}", model=model) as span:
            started = time.perf_counter()
            response = self._client.chat.completions.parse(
                model=model,
                messages=list(messages),  # type: ignore[arg-type]
                response_format=response_format,
                **kwargs,
            )
            elapsed = time.perf_counter() - started
            record = self._record(model, operation, response.usage, elapsed)
            span.set_attribute("llm.prompt_tokens", record.prompt_tokens)
            span.set_attribute("llm.completion_tokens", record.completion_tokens)
            span.set_attribute("llm.cost_usd", record.cost_usd)
        return response

    # --- embeddingi ---
    def embed(self, texts: Sequence[str], *, operation: str = "embed") -> list[list[float]]:
        """Zamienia teksty na wektory (embeddingi). Wysyła je paczkami (batching)."""
        model = self.settings.embedding_model
        vectors: list[list[float]] = []
        with traced(f"llm.{operation}", model=model, texts=len(texts)):
            for start in range(0, len(texts), self.EMBED_BATCH):
                batch = list(texts[start : start + self.EMBED_BATCH])
                started = time.perf_counter()
                response = self._client.embeddings.create(model=model, input=batch)
                self._record(model, operation, response.usage, time.perf_counter() - started)
                # API zwraca wyniki z indeksem — sortujemy dla pewności kolejności.
                vectors.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
        return vectors

    # --- wspólne liczenie zużycia ---
    def _record(self, model: str, operation: str, usage: Any, elapsed_s: float) -> LLMCallRecord:
        prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
        completion_tokens = getattr(usage, "completion_tokens", 0) or 0
        details = getattr(usage, "prompt_tokens_details", None)
        cached_tokens = (getattr(details, "cached_tokens", 0) or 0) if details else 0
        cost = estimate_cost_usd(model, prompt_tokens, cached_tokens, completion_tokens)

        record = LLMCallRecord(
            model=model,
            operation=operation,
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            latency_ms=int(elapsed_s * 1000),
        )
        LLM_TOKENS.labels(model, "prompt").inc(prompt_tokens)
        LLM_TOKENS.labels(model, "cached").inc(cached_tokens)
        LLM_TOKENS.labels(model, "completion").inc(completion_tokens)
        LLM_COST.labels(model).inc(cost)
        LLM_LATENCY.labels(model, operation).observe(elapsed_s)
        tracker = current_usage.get()
        if tracker is not None:
            tracker.add(record)
        log.debug(
            "llm_call",
            model=model,
            operation=operation,
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            cost_usd=round(cost, 6),
            ms=record.latency_ms,
        )
        return record
