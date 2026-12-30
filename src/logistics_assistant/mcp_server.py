"""Serwer MCP: `logistics mcp` (stdio) albo `logistics mcp --http`.

Używa tych samych narzędzi i tego samego `ToolExecutor` co agent, więc walidacja,
timeouty i maskowanie są wspólne. Tryb HTTP wymaga tokenu Bearer.
"""

from __future__ import annotations

import hmac
import inspect
import json
from typing import Annotated, Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from logistics_assistant.agent.tools import Tool, ToolContext, ToolExecutor
from logistics_assistant.observability import get_logger
from logistics_assistant.pii import mask_pii
from logistics_assistant.rag import store
from logistics_assistant.rag.retriever import AccessScope
from logistics_assistant.services import Services, build_services

log = get_logger(__name__)

INSTRUCTIONS = (
    "Serwer danych magazynowych (WMS) sieci RTV/AGD: magazyny KRK1, WRO1, PRG1. "
    "Narzędzia są tylko do odczytu. Jeśli nie znasz SKU, użyj search_products. "
    "Pytania o procedury i kody błędów kieruj do search_procedures."
)


def _signature_from_args_model(tool: Tool) -> inspect.Signature:
    """Buduje sygnaturę funkcji Pythona z modelu Pydantic argumentów narzędzia.

    SDK MCP generuje schemat wejścia (JSON Schema) z sygnatury funkcji — dzięki
    temu opisy, typy i ograniczenia pól są IDENTYCZNE jak w agencie.
    """
    params = []
    for name, field in tool.args_model.model_fields.items():
        # Annotated budowane dynamicznie (typ + ograniczenia + opis pola) — mypy nie umie tego sprawdzić.
        annotation = Annotated[(field.annotation, *field.metadata, Field(description=field.description))]  # type: ignore[name-defined]
        default = inspect.Parameter.empty if field.is_required() else field.default
        params.append(inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation))
    return inspect.Signature(params, return_annotation=str)


def _make_tool_fn(tool: Tool, executor: ToolExecutor, ctx: ToolContext) -> Any:
    async def fn(**kwargs: Any) -> str:
        # Narzędzia są synchroniczne (baza, API OpenAI) — uruchamiamy je w wątku,
        # żeby nie blokować pętli zdarzeń serwera obsługującej innych klientów.
        content, record = await anyio.to_thread.run_sync(
            executor.execute, tool.name, json.dumps(kwargs, default=str, ensure_ascii=False), ctx
        )
        log.info("mcp_tool_call", tool=tool.name, status=record.status, ms=record.latency_ms)  # log audytowy
        return content

    fn.__name__ = tool.name
    fn.__doc__ = tool.description
    fn.__signature__ = _signature_from_args_model(tool)  # type: ignore[attr-defined]
    return fn


def create_mcp_server(services: Services) -> MCPServer:
    settings = services.settings
    scope = AccessScope.for_user(settings.mcp_access_role)
    ctx = ToolContext(scope=scope)
    executor = ToolExecutor(services.tools, settings.tool_timeout_s)
    mcp = MCPServer(name="logistics-assistant", version="0.1.0", instructions=INSTRUCTIONS)

    # --- narzędzia ---
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                open_world_hint=False)
    for tool in services.tools.values():
        mcp.add_tool(_make_tool_fn(tool, executor, ctx), name=tool.name, description=tool.description,
                     annotations=read_only)

    # --- zasoby ---
    @mcp.resource("wms://warehouses", name="warehouses", description="Lista magazynów", mime_type="application/json")
    def warehouses() -> str:
        return json.dumps(services.repo.list_warehouses(), ensure_ascii=False)

    @mcp.resource("wms://products/{sku}", name="product", description="Karta towaru (kartoteka SKU)",
                  mime_type="application/json")
    def product(sku: str) -> str:
        data = services.repo.get_product(sku)
        return json.dumps(data or {"error": f"Nie ma towaru {sku}"}, ensure_ascii=False, default=str)

    @mcp.resource("wms://procedures", name="procedures", description="Spis dokumentów (procedury, instrukcje)",
                  mime_type="application/json")
    def procedures() -> str:
        docs = [d for d in store.list_documents(services.retriever.engine) if d["access_level"] in scope.levels]
        return json.dumps(docs, ensure_ascii=False)

    @mcp.resource("wms://procedures/{doc_id}", name="procedure", description="Pełna treść dokumentu",
                  mime_type="text/markdown")
    def procedure(doc_id: str) -> str:
        doc = store.get_document_text(services.retriever.engine, doc_id)
        if doc is None or doc["access_level"] not in scope.levels:
            return f"Brak dokumentu {doc_id} lub brak uprawnień."
        return mask_pii("\n\n".join(doc["chunks"]))

    return mcp


class BearerAuthMiddleware:
    """Proste uwierzytelnianie tokenem dla transportu HTTP (warstwa ASGI przed serwerem MCP).

    `hmac.compare_digest` porównuje napisy w stałym czasie — atakujący nie zgadnie
    tokenu znak po znaku, mierząc czas odpowiedzi (timing attack).
    W produkcji zamiast stałego tokenu użylibyśmy OAuth 2.1 (SDK MCP to wspiera).
    """

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            if not hmac.compare_digest(headers.get("authorization", ""), self.expected):
                log.warning("mcp_unauthorized", path=scope.get("path"))
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def run(http: bool = False, host: str | None = None, port: int | None = None) -> None:
    services = build_services()
    mcp = create_mcp_server(services)
    if not http:
        mcp.run("stdio")  # komunikacja przez stdin/stdout — logi idą na stderr
        return

    import uvicorn

    settings = services.settings
    host = host or settings.mcp_host
    app = BearerAuthMiddleware(mcp.streamable_http_app(host=host), settings.mcp_auth_token.get_secret_value())
    log.info("mcp_http_started", url=f"http://{host}:{port or settings.mcp_port}/mcp")
    uvicorn.run(app, host=host, port=port or settings.mcp_port, log_level="warning")
