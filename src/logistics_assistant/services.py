"""Składanie aplikacji z części (dependency injection "ręcznie").

Każdy komponent dostaje swoje zależności w konstruktorze (zamiast tworzyć je
sam). Dzięki temu w testach łatwo podmienić np. prawdziwy model na atrapę,
a w produkcji — Redis na inny magazyn. Ta funkcja to jedyne miejsce, które
wie, JAK połączyć wszystko w całość; używają jej API, CLI, serwer MCP i ewaluacja.
"""

from __future__ import annotations

from dataclasses import dataclass

import redis

from logistics_assistant.agent.agent import Agent
from logistics_assistant.agent.router import Router
from logistics_assistant.agent.tools import Tool, ToolExecutor, build_tools
from logistics_assistant.assistant import Assistant
from logistics_assistant.cache import InMemorySemanticCache, NullCache, RedisSemanticCache, SemanticCache
from logistics_assistant.config import Settings, get_settings
from logistics_assistant.db.engine import create_readonly_engine
from logistics_assistant.db.repository import WmsRepository
from logistics_assistant.history import HistoryStore, InMemoryHistoryStore, RedisHistoryStore
from logistics_assistant.llm import LLM, LLMClient
from logistics_assistant.observability import get_logger, setup
from logistics_assistant.rag.answerer import RagAnswerer
from logistics_assistant.rag.reranker import LLMReranker, NoopReranker, Reranker
from logistics_assistant.rag.retriever import HybridRetriever

log = get_logger(__name__)


@dataclass
class Services:
    settings: Settings
    llm: LLM
    repo: WmsRepository
    retriever: HybridRetriever
    tools: dict[str, Tool]
    assistant: Assistant
    redis: redis.Redis | None


def connect_redis(settings: Settings) -> redis.Redis | None:
    """Łączy z Redisem; gdy jest niedostępny — zwraca None (aplikacja działa dalej bez niego)."""
    try:
        client = redis.Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=2,
                                      socket_connect_timeout=2)
        client.ping()
        return client
    except redis.RedisError as exc:
        log.warning("redis_unavailable_using_memory", error=str(exc))
        return None


def build_services(settings: Settings | None = None, llm: LLM | None = None,
                   use_redis: bool = True) -> Services:
    settings = settings or get_settings()
    setup(settings)
    llm = llm or LLMClient(settings)

    engine = create_readonly_engine(settings)
    repo = WmsRepository(engine)
    reranker: Reranker = (LLMReranker(llm, settings.reranker_model) if settings.reranker == "llm"
                          else NoopReranker())
    retriever = HybridRetriever(settings, llm, engine, reranker)
    tools = build_tools(repo, retriever)

    redis_client = connect_redis(settings) if use_redis else None
    history: HistoryStore
    cache: SemanticCache
    if redis_client is not None:
        history = RedisHistoryStore(redis_client, settings.history_max_messages, settings.history_ttl_s)
        cache = RedisSemanticCache(redis_client, settings.semantic_cache_threshold, settings.semantic_cache_ttl_s,
                                   settings.semantic_cache_max_entries)
    else:
        history = InMemoryHistoryStore(settings.history_max_messages)
        cache = InMemorySemanticCache(settings.semantic_cache_threshold, settings.semantic_cache_max_entries)
    if not settings.semantic_cache_enabled:
        cache = NullCache()

    assistant = Assistant(
        settings=settings,
        llm=llm,
        router=Router(llm, settings.router_model),
        agent=Agent(llm, tools, ToolExecutor(tools, settings.tool_timeout_s), settings.agent_max_steps),
        retriever=retriever,
        answerer=RagAnswerer(llm, settings.rag_model),
        history=history,
        cache=cache,
    )
    return Services(settings=settings, llm=llm, repo=repo, retriever=retriever, tools=tools,
                    assistant=assistant, redis=redis_client)
