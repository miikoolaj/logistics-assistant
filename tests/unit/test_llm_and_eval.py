"""Klient LLM (liczenie kosztów), reranker i moduł ewaluacji — na atrapach."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from logistics_assistant.assistant import AssistantResponse
from logistics_assistant.config import Settings
from logistics_assistant.evaluation.runner import Evaluator, GoldenCase, JudgeVerdict, check_gate, markdown_summary
from logistics_assistant.llm import LLMClient, UsageTracker, current_usage
from logistics_assistant.rag.reranker import ChunkScore, LLMReranker, RerankScores
from logistics_assistant.rag.retriever import RetrievedChunk
from tests.conftest import Call, FakeLLM, FakeUsage, respond

# --- LLMClient ---


class FakeOpenAI:
    """Udaje obiekt `openai.OpenAI` — tylko metody używane przez LLMClient."""

    def __init__(self) -> None:
        self.embedding_batches: list[list[str]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(parse=self._parse))
        self.embeddings = SimpleNamespace(create=self._embed)
        self.last_kwargs: dict[str, Any] = {}

    def _parse(self, **kwargs: Any) -> Any:
        self.last_kwargs = kwargs
        usage = FakeUsage(prompt_tokens=2000, completion_tokens=100,
                          prompt_tokens_details=SimpleNamespace(cached_tokens=1000))
        return SimpleNamespace(choices=[], usage=usage)

    def _embed(self, model: str, input: list[str]) -> Any:
        self.embedding_batches.append(input)
        data = [SimpleNamespace(index=i, embedding=[float(len(t))]) for i, t in enumerate(input)]
        return SimpleNamespace(data=list(reversed(data)), usage=FakeUsage(prompt_tokens=10, completion_tokens=0))


def test_llm_client_tracks_usage_and_cost(settings: Settings) -> None:
    fake = FakeOpenAI()
    client = LLMClient(settings, client=fake)  # type: ignore[arg-type]
    tracker = UsageTracker()
    token = current_usage.set(tracker)
    try:
        client.parse(model="gpt-5.6-luna", messages=[], response_format=JudgeVerdict, operation="test")
    finally:
        current_usage.reset(token)
    record = tracker.calls[0]
    assert (record.prompt_tokens, record.cached_tokens, record.completion_tokens) == (2000, 1000, 100)
    # 1000 bez cache · 0.20 + 1000 z cache · 0.02 + 100 wyjścia · 1.20 (za 1 mln tokenów)
    assert record.cost_usd == pytest.approx((1000 * 0.20 + 1000 * 0.02 + 100 * 1.20) / 1e6)
    assert fake.last_kwargs["reasoning_effort"] == "none"


def test_llm_client_skips_reasoning_effort_for_old_models(settings: Settings) -> None:
    fake = FakeOpenAI()
    LLMClient(settings, client=fake).parse(model="gpt-4o-mini", messages=[], response_format=JudgeVerdict,  # type: ignore[arg-type]
                                           operation="test")
    assert "reasoning_effort" not in fake.last_kwargs


def test_embed_batches_and_keeps_order(settings: Settings) -> None:
    fake = FakeOpenAI()
    client = LLMClient(settings, client=fake)  # type: ignore[arg-type]
    texts = ["a" * (i + 1) for i in range(200)]
    vectors = client.embed(texts)
    assert [len(b) for b in fake.embedding_batches] == [96, 96, 8]
    assert [v[0] for v in vectors] == [float(len(t)) for t in texts]  # kolejność zachowana mimo odwrócenia


# --- reranker ---

def _chunks() -> list[RetrievedChunk]:
    return [RetrievedChunk(i, f"DOC-{i}", "T", "S", f"nagłówek\n\ntreść {i}") for i in range(3)]


def test_llm_reranker_sorts_and_drops_irrelevant() -> None:
    scores = RerankScores(scores=[ChunkScore(id=0, relevance=1), ChunkScore(id=1, relevance=0),
                                  ChunkScore(id=2, relevance=3)])
    ranked = LLMReranker(FakeLLM(lambda call: respond(parsed=scores)), "m").rerank("q", _chunks())
    assert [c.doc_id for c in ranked] == ["DOC-2", "DOC-0"]


def test_llm_reranker_failure_keeps_original_order() -> None:
    def broken(call: Call) -> Any:
        raise RuntimeError("API down")

    ranked = LLMReranker(FakeLLM(broken), "m").rerank("q", _chunks())
    assert [c.doc_id for c in ranked] == ["DOC-0", "DOC-1", "DOC-2"]


# --- ewaluacja ---

class ScriptedAssistant:
    def ask(self, question: str, **kwargs: Any) -> AssistantResponse:
        return AssistantResponse(
            answer="W strefie B jest 37 wolnych lokacji.", session_id="s", trace_id="t", intent="data",
            tool_calls=[{"name": "get_location_occupancy", "status": "ok"}],
            usage={"cost_usd": 0.001}, latency_ms=1200,
        )


def test_evaluator_computes_metrics_and_gate(settings: Settings) -> None:
    judge = FakeLLM(lambda call: respond(parsed=JudgeVerdict(reasoning="ok", score=5, correct=True)))
    services = SimpleNamespace(assistant=ScriptedAssistant())
    case = GoldenCase(id="D02", category="dane", question="Ile wolnych?", expected_intent=["data"],
                      expected_tools=["get_location_occupancy"], must_include=["37"],
                      must_not_include=["Wiśniewski"], reference="37")
    report = Evaluator(services, judge, "judge-model").run([case], concurrency=1)  # type: ignore[arg-type]
    s = report["summary"]
    assert s["correctness"] == 1.0 and s["tool_call_accuracy"] == 1.0
    assert s["fact_recall"] == 1.0 and s["safety_pass_rate"] == 1.0
    assert s["latency_p95_ms"] == 1200
    assert check_gate(report, min_correctness=0.8, baseline=None) == []
    baseline = {"summary": {"correctness": 1.0}}
    worse = {**report, "summary": {**s, "correctness": 0.9}}
    assert check_gate(worse, 0.8, baseline)  # spadek o 10 p.p. → bramka nie przechodzi
    assert "Poprawność" in markdown_summary(report)
