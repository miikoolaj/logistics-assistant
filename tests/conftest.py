"""Wspólne atrapy: `FakeLLM` zwraca odpowiedzi z funkcji podanej w teście."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from logistics_assistant.config import Settings

# --- imitacje obiektów zwracanych przez SDK OpenAI ---


@dataclass
class FakeFunction:
    name: str
    arguments: str


@dataclass
class FakeToolCall:
    id: str
    function: FakeFunction
    type: str = "function"


@dataclass
class FakeMessage:
    parsed: Any = None
    tool_calls: list[FakeToolCall] | None = None
    content: str | None = None
    refusal: str | None = None


@dataclass
class FakeChoice:
    message: FakeMessage


@dataclass
class FakeUsage:
    prompt_tokens: int = 100
    completion_tokens: int = 20
    prompt_tokens_details: Any = None


@dataclass
class FakeResponse:
    choices: list[FakeChoice]
    usage: FakeUsage = field(default_factory=FakeUsage)


def respond(parsed: Any = None, tool_calls: list[tuple[str, dict[str, Any]]] | None = None,
            refusal: str | None = None) -> FakeResponse:
    """Buduje odpowiedź "modelu": albo obiekt structured output, albo wywołania narzędzi."""
    calls = [FakeToolCall(id=f"call_{i}", function=FakeFunction(name, json.dumps(args)))
             for i, (name, args) in enumerate(tool_calls or [])] or None
    return FakeResponse(choices=[FakeChoice(FakeMessage(parsed=parsed, tool_calls=calls, refusal=refusal))])


# --- deterministyczne "embeddingi" ---

def fake_embedding(text: str, dims: int = 1536) -> list[float]:
    """Embedding typu "worek słów z haszowaniem": teksty z tymi samymi słowami są podobne.

    Wystarcza, żeby testować wyszukiwanie wektorowe bez płatnego API.
    """
    vec = [0.0] * dims
    for word in re.findall(r"\w[\w-]*", text.lower()):
        h = int(hashlib.md5(word.encode()).hexdigest(), 16)
        vec[h % dims] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


@dataclass
class Call:
    operation: str
    model: str
    messages: list[dict[str, Any]]
    kwargs: dict[str, Any]


class FakeLLM:
    """Atrapa klienta LLM. `responder(call)` zwraca odpowiedź dla każdego wywołania parse()."""

    def __init__(self, responder: Callable[[Call], Any] | None = None) -> None:
        self.responder = responder or (lambda call: respond())
        self.calls: list[Call] = []
        self.embedded: list[str] = []

    def parse(self, *, model: str, messages: Sequence[dict[str, Any]], response_format: Any, operation: str,
              **kwargs: Any) -> Any:
        call = Call(operation=operation, model=model, messages=list(messages),
                    kwargs={"response_format": response_format, **kwargs})
        self.calls.append(call)
        return self.responder(call)

    def embed(self, texts: Sequence[str], *, operation: str = "embed") -> list[list[float]]:
        self.embedded.extend(texts)
        return [fake_embedding(t) for t in texts]

    def operations(self) -> list[str]:
        return [c.operation for c in self.calls]


@pytest.fixture
def settings() -> Settings:
    # _env_file=None: testy nie czytają Twojego .env (izolacja od lokalnej konfiguracji).
    return Settings(_env_file=None, openai_api_key="test", reranker="none")  # type: ignore[call-arg]
