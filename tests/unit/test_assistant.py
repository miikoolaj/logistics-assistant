"""Orkiestrator: routing, wybór modelu, cache semantyczny, obsługa błędów."""

from __future__ import annotations

from typing import Any

import httpx
import openai

from logistics_assistant.agent.agent import AgentAnswer, AgentResult
from logistics_assistant.agent.router import RouteDecision, Router
from logistics_assistant.assistant import Assistant
from logistics_assistant.cache import InMemorySemanticCache
from logistics_assistant.config import Settings
from logistics_assistant.history import InMemoryHistoryStore
from logistics_assistant.rag.answerer import RagAnswer, RagAnswerer
from logistics_assistant.rag.retriever import RetrievalResult, RetrievedChunk
from tests.conftest import Call, FakeLLM, fake_embedding, respond


class FakeRetriever:
    def __init__(self) -> None:
        self.searches = 0

    def corpus_version(self) -> str:
        return "v1"

    def search(self, query: str, scope: Any, top_k: int | None = None,
               query_embedding: list[float] | None = None) -> RetrievalResult:
        self.searches += 1
        chunk = RetrievedChunk(1, "INS-01", "Kody błędów", "E-214", "nagłówek\n\nE-214 = lokacja zablokowana")
        return RetrievalResult(chunks=[chunk], query_embedding=query_embedding or [], corpus_version="v1")


class FakeAgent:
    def __init__(self) -> None:
        self.models: list[str] = []

    def run(self, question: str, *, model: str, **kwargs: Any) -> AgentResult:
        self.models.append(model)
        return AgentResult(answer=f"odpowiedź agenta ({model})", sources=["get_order_status"])


def route(intent: str, complexity: str = "simple", reply: str | None = None) -> RouteDecision:
    return RouteDecision(intent=intent, complexity=complexity, standalone_question="Co oznacza E-214?",  # type: ignore[arg-type]
                         reply=reply)


def build(settings: Settings, decision: RouteDecision) -> tuple[Assistant, FakeLLM, FakeRetriever, FakeAgent]:
    def responder(call: Call) -> Any:
        if call.operation == "router":
            return respond(parsed=decision)
        if call.operation == "rag_answer":
            return respond(parsed=RagAnswer(answer="E-214 to lokacja zablokowana [INS-01]",
                                            cited_doc_ids=["INS-01", "WYMYSLONY-99"], found_in_context=True))
        return respond(parsed=AgentAnswer(answer="?", sources=[]))

    llm = FakeLLM(responder)
    retriever, agent = FakeRetriever(), FakeAgent()
    assistant = Assistant(settings, llm, Router(llm, "router-model"), agent, retriever,  # type: ignore[arg-type]
                          RagAnswerer(llm, "rag-model"), InMemoryHistoryStore(), InMemorySemanticCache(0.92))
    return assistant, llm, retriever, agent


def test_smalltalk_is_answered_by_router(settings: Settings) -> None:
    assistant, llm, retriever, agent = build(settings, route("smalltalk", reply="Cześć!"))
    r = assistant.ask("Cześć")
    assert r.answer == "Cześć!"
    assert llm.operations() == ["router"]
    assert agent.models == [] and retriever.searches == 0


def test_procedure_uses_rag_and_semantic_cache(settings: Settings) -> None:
    assistant, llm, retriever, _ = build(settings, route("procedure"))
    first = assistant.ask("Co oznacza E-214?", session_id="s1")
    assert first.intent == "procedure" and not first.cached
    assert first.sources == ["INS-01"]  # źródło spoza kontekstu (WYMYSLONY-99) zostało odfiltrowane
    second = assistant.ask("Co oznacza E-214?", session_id="s2")
    assert second.cached
    assert second.answer == first.answer
    assert retriever.searches == 1                         # drugi raz bez wyszukiwania…
    assert llm.operations().count("rag_answer") == 1       # …i bez generowania


def test_data_question_uses_model_routing(settings: Settings) -> None:
    assistant, _, _, agent = build(settings, route("data", "simple"))
    assistant.ask("Status 4471?")
    assistant2, _, _, agent2 = build(settings, route("data", "complex"))
    assistant2.ask("Dlaczego 4471 stoi?")
    assert agent.models == [settings.agent_model_simple]
    assert agent2.models == [settings.agent_model_complex]


def test_history_is_saved_and_passed_to_router(settings: Settings) -> None:
    assistant, llm, _, _ = build(settings, route("data"))
    assistant.ask("Pierwsze pytanie", session_id="s")
    assistant.ask("Drugie pytanie", session_id="s")
    router_calls = [c for c in llm.calls if c.operation == "router"]
    assert "Pierwsze pytanie" in router_calls[1].messages[-1]["content"]


def test_api_error_returns_friendly_message(settings: Settings) -> None:
    def broken(call: Call) -> Any:
        raise openai.APIConnectionError(request=httpx.Request("POST", "https://api.openai.com"))

    assistant, _, _, _ = build(settings, route("data"))
    assistant.router = Router(FakeLLM(broken), "m")
    r = assistant.ask("Status 4471?")
    assert r.status == "error"
    assert "niedostępna" in r.answer
    assert r.trace_id  # identyfikator do zgłoszenia błędu


def test_too_long_question_is_rejected(settings: Settings) -> None:
    assistant, llm, _, _ = build(settings, route("data"))
    r = assistant.ask("x" * 5000)
    assert r.intent == "rejected"
    assert llm.calls == []


def test_semantic_cache_requires_same_identifiers() -> None:
    cache = InMemorySemanticCache(threshold=0.5)
    emb = fake_embedding("co oznacza błąd na skanerze")
    cache.store("ns", emb, "Co oznacza błąd E-214?", {"answer": "A"})
    assert cache.lookup("ns", emb, "Co oznacza błąd E-214?") is not None
    assert cache.lookup("ns", emb, "Co oznacza błąd E-412?") is None   # inny kod → brak trafienia
    assert cache.lookup("inny-ns", emb, "Co oznacza błąd E-214?") is None  # inna wersja bazy / uprawnienia
