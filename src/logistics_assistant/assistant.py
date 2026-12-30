"""Orkiestrator: router, potem RAG (z cache) albo agent, na końcu zapis historii i metryk."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict
from typing import Any

import openai
import structlog
from pydantic import BaseModel, Field

from logistics_assistant.agent.agent import Agent
from logistics_assistant.agent.router import RouteDecision, Router
from logistics_assistant.agent.tools import ToolContext
from logistics_assistant.cache import SemanticCache
from logistics_assistant.config import Settings
from logistics_assistant.history import HistoryStore
from logistics_assistant.llm import LLM, UsageTracker, current_usage
from logistics_assistant.observability import CHAT_LATENCY, CHAT_REQUESTS, current_trace_id, get_logger, traced
from logistics_assistant.rag.answerer import RagAnswerer
from logistics_assistant.rag.retriever import AccessScope, HybridRetriever, UserRole

log = get_logger(__name__)

DEFAULT_SMALLTALK = (
    "Cześć! Jestem asystentem magazynu. Mogę sprawdzić stany i lokacje towarów, zajętość stref, "
    "status zamówień i dostaw oraz wyjaśnić procedury (np. co zrobić przy braku towaru)."
)


class AssistantResponse(BaseModel):
    """Odpowiedź zwracana przez API i CLI — zawiera też informacje diagnostyczne."""

    answer: str
    session_id: str
    trace_id: str
    intent: str
    complexity: str | None = None
    model: str | None = None
    standalone_question: str | None = None
    sources: list[str] = Field(default_factory=list)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    retrieved: list[dict[str, Any]] = Field(default_factory=list)
    cached: bool = False
    latency_ms: int = 0
    usage: dict[str, Any] = Field(default_factory=dict)
    status: str = "ok"


class Assistant:
    MAX_QUESTION_CHARS = 2000  # dłuższe pytania odrzucamy (koszt, ryzyko ataków na prompt)

    def __init__(self, settings: Settings, llm: LLM, router: Router, agent: Agent, retriever: HybridRetriever,
                 answerer: RagAnswerer, history: HistoryStore, cache: SemanticCache) -> None:
        self.settings = settings
        self.llm = llm
        self.router = router
        self.agent = agent
        self.retriever = retriever
        self.answerer = answerer
        self.history = history
        self.cache = cache

    def ask(self, question: str, *, session_id: str | None = None, user_role: UserRole = "operator",
            warehouse: str | None = None) -> AssistantResponse:
        session_id = session_id or uuid.uuid4().hex
        question = question.strip()
        tracker = UsageTracker()
        usage_token = current_usage.set(tracker)
        started = time.perf_counter()

        with traced("assistant.ask", session_id=session_id, user_role=user_role, warehouse=warehouse):
            # Gdy tracing nie jest skonfigurowany (np. w testach), generujemy własny identyfikator.
            trace_id = current_trace_id() or uuid.uuid4().hex
            # Od teraz każdy log (także z narzędzi i wywołań LLM) ma trace_id i session_id.
            structlog.contextvars.bind_contextvars(trace_id=trace_id, session_id=session_id)
            response = AssistantResponse(answer="", session_id=session_id, trace_id=trace_id, intent="unknown")
            try:
                if not question:
                    response.answer, response.intent = "Zadaj pytanie dotyczące pracy magazynu.", "empty"
                elif len(question) > self.MAX_QUESTION_CHARS:
                    response.answer = f"Pytanie jest za długie (maks. {self.MAX_QUESTION_CHARS} znaków)."
                    response.intent = "rejected"
                else:
                    self._handle(question, session_id, user_role, warehouse, response)
                    self.history.append(session_id, [{"role": "user", "content": question},
                                                     {"role": "assistant", "content": response.answer}])
            except openai.APIError as exc:
                log.error("llm_api_error", error=str(exc), error_type=type(exc).__name__)
                response.answer = "Usługa AI jest chwilowo niedostępna. Spróbuj ponownie za chwilę."
                response.status = "error"
            except Exception:
                log.exception("assistant_failed")
                response.answer = "Wystąpił nieoczekiwany błąd. Zgłoś go, podając identyfikator: " + trace_id
                response.status = "error"
            finally:
                response.latency_ms = int((time.perf_counter() - started) * 1000)
                response.usage = tracker.summary()
                current_usage.reset(usage_token)
                CHAT_REQUESTS.labels(response.intent, response.status).inc()
                CHAT_LATENCY.labels(response.intent).observe(response.latency_ms / 1000)
                log.info("chat_answered", intent=response.intent, model=response.model, cached=response.cached,
                         latency_ms=response.latency_ms, status=response.status, **response.usage)
                structlog.contextvars.unbind_contextvars("trace_id", "session_id")
        return response

    def _handle(self, question: str, session_id: str, user_role: UserRole, warehouse: str | None,
                response: AssistantResponse) -> None:
        history = self.history.get(session_id)
        route: RouteDecision = self.router.route(question, history)
        response.intent, response.complexity = route.intent, route.complexity
        response.standalone_question = route.standalone_question
        scope = AccessScope.for_user(user_role, warehouse)

        if route.intent in ("smalltalk", "out_of_scope"):
            response.answer = route.reply or DEFAULT_SMALLTALK
            response.model = self.settings.router_model
        elif route.intent == "procedure":
            self._answer_from_docs(route.standalone_question, scope, response)
        else:
            model = (self.settings.agent_model_complex if route.complexity == "complex"
                     else self.settings.agent_model_simple)
            result = self.agent.run(question, model=model, ctx=ToolContext(scope=scope), user_role=user_role,
                                    warehouse=warehouse, history=history)
            response.answer, response.sources, response.model = result.answer, result.sources, model
            response.tool_calls = [asdict(r) for r in result.tool_calls]

    def _answer_from_docs(self, question: str, scope: AccessScope, response: AssistantResponse) -> None:
        response.model = self.settings.rag_model
        embedding = self.llm.embed([question], operation="embed_query")[0]
        namespace = f"{self.retriever.corpus_version()}:{scope.cache_key()}"

        cached = self.cache.lookup(namespace, embedding, question)
        if cached:
            response.answer, response.sources = cached["answer"], cached.get("sources", [])
            response.cached = True
            response.retrieved = [{"cached_question": cached.get("cached_question"),
                                   "similarity": cached.get("cache_similarity")}]
            return

        result = self.retriever.search(question, scope, query_embedding=embedding)
        rag = self.answerer.answer(question, result.chunks)
        response.answer, response.sources = rag.answer, rag.cited_doc_ids
        response.retrieved = [
            {"doc_id": c.doc_id, "section": c.section, "vector_rank": c.vector_rank, "bm25_rank": c.bm25_rank,
             "rrf_score": c.rrf_score, "rerank_score": c.rerank_score, "text": c.body}
            for c in result.chunks
        ]
        if rag.found_in_context:  # "nie wiem" nie cache'ujemy — może dokumentacja zaraz się pojawi
            self.cache.store(namespace, embedding, question, {"answer": rag.answer, "sources": rag.cited_doc_ids})
