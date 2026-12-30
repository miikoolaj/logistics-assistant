"""Narzędzia agenta i ich wykonywanie.

Argumenty waliduje Pydantic, zapytania są gotowe (model nie pisze SQL), a wynik
jest maskowany i ucinany do limitu. Te same definicje wystawia `mcp_server.py`.
"""

from __future__ import annotations

import contextvars
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import openai
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from logistics_assistant.db.repository import WmsRepository
from logistics_assistant.observability import TOOL_CALLS, TOOL_LATENCY, get_logger, traced
from logistics_assistant.pii import mask_pii
from logistics_assistant.rag.retriever import AccessScope, HybridRetriever

log = get_logger(__name__)

WarehouseCode = Literal["KRK1", "WRO1", "PRG1"]
OrderStatus = Literal["nowe", "w_kompletacji", "skompletowane", "wysłane", "wstrzymane", "anulowane"]


# Schematy argumentów — z nich powstaje JSON Schema wysyłany do modelu.
# Docstring klasy = opis narzędzia dla modelu; description pól = opis argumentów.


class _Args(BaseModel):
    # extra="forbid": nieznane argumenty = błąd walidacji (model nie przemyci dodatkowych pól).
    model_config = ConfigDict(extra="forbid")


class ListWarehouses(_Args):
    """Lista magazynów sieci (kod, nazwa, miasto, kraj, powierzchnia)."""


class SearchProducts(_Args):
    """Wyszukuje towary w kartotece po fragmencie nazwy, marki lub SKU. Użyj, gdy nie znasz dokładnego SKU."""

    query: str = Field(min_length=2, max_length=80,
                       description="Słowa z nazwy towaru, marki lub fragment SKU, np. 'pralka nordis 800'")


class GetStockLevel(_Args):
    """Stan magazynowy towaru: ilość dostępna i zablokowana, rozbicie na magazyny i lokacje."""

    sku: str = Field(pattern=r"^[A-Z]{3}-[A-Z]{2,3}-\d{4}$", description="Dokładny SKU, np. AGD-PRL-0007")
    warehouse_code: WarehouseCode | None = Field(default=None, description="Kod magazynu lub null = wszystkie")


class GetLocationOccupancy(_Args):
    """Zajętość lokacji: liczba wszystkich, zajętych, zablokowanych i wolnych lokacji per magazyn i strefa."""

    warehouse_code: WarehouseCode | None = Field(default=None, description="Kod magazynu lub null = wszystkie")
    zone_code: Literal["A", "B", "C", "D", "R"] | None = Field(default=None, description="Kod strefy lub null")
    location_type: Literal["paletowa", "półkowa", "przepływowa"] | None = Field(
        default=None, description="Typ lokacji lub null")


class GetOrderStatus(_Args):
    """Status zamówienia: nagłówek, linie (zamówiono/pobrano/brakuje, dostępność i zablokowane lokacje) oraz wysyłka."""

    order_number: int = Field(ge=1, le=99_999_999, description="Numer zamówienia, np. 4471")
    include_lines: bool = Field(default=True, description="Czy zwrócić linie zamówienia z analizą braków")


class FindOrders(_Args):
    """Wyszukuje zamówienia po statusie, magazynie, priorytecie i terminie. Zwraca łączną liczbę, rozbicie wg statusu
    i powodu wstrzymania (dla CAŁEGO zbioru — używaj go do liczenia) oraz listę zamówień uciętą do `limit`."""

    status: OrderStatus | None = Field(default=None, description="Status zamówienia lub null")
    warehouse_code: WarehouseCode | None = Field(default=None, description="Kod magazynu lub null")
    priority: Literal["normalny", "wysoki", "pilny"] | None = Field(default=None, description="Priorytet lub null")
    due_before: date | None = Field(default=None, description="Termin wysyłki nie później niż (RRRR-MM-DD) lub null")
    limit: int = Field(default=10, ge=1, le=25, description="Maksymalna liczba zwróconych zamówień")


class GetInboundDeliveries(_Args):
    """Zapowiedziane dostawy od dostawców (ASN): termin, status, liczba palet, rampa, uwagi."""

    warehouse_code: WarehouseCode | None = Field(default=None, description="Kod magazynu lub null")
    date_from: date | None = Field(default=None, description="Od daty (RRRR-MM-DD) lub null")
    date_to: date | None = Field(default=None, description="Do daty (RRRR-MM-DD) lub null")
    status: Literal["zapowiedziana", "w_rozładunku", "przyjęta", "opóźniona", "anulowana"] | None = Field(
        default=None, description="Status dostawy lub null")


class SearchProcedures(_Args):
    """Przeszukuje dokumentację magazynu (procedury SOP, instrukcje WMS, kody błędów, BHP, polityki, zgłoszenia)."""

    query: str = Field(min_length=3, max_length=300,
                       description="Pytanie lub słowa kluczowe, np. 'co zrobić przy braku towaru'")


# Rejestr narzędzi


@dataclass
class ToolContext:
    """Informacje o użytkowniku potrzebne narzędziom (np. do filtrowania dokumentów)."""

    scope: AccessScope


@dataclass
class Tool:
    name: str
    args_model: type[_Args]
    handler: Callable[[Any, ToolContext], Any]

    @property
    def description(self) -> str:
        return (self.args_model.__doc__ or "").strip()

    def openai_schema(self) -> dict[str, Any]:
        """Definicja narzędzia w formacie OpenAI (tryb strict — model musi trzymać się schematu)."""
        return dict(openai.pydantic_function_tool(self.args_model, name=self.name, description=self.description))

    def run(self, args: _Args, ctx: ToolContext) -> Any:
        """Wykonuje narzędzie i maskuje dane osobowe w wyniku."""
        return mask_pii(self.handler(args, ctx))


def build_tools(repo: WmsRepository, retriever: HybridRetriever | None) -> dict[str, Tool]:
    """Tworzy narzędzia powiązane z konkretnym repozytorium i wyszukiwarką."""

    def search_procedures(a: SearchProcedures, ctx: ToolContext) -> Any:
        if retriever is None:
            return {"error": "Wyszukiwarka dokumentów jest niedostępna."}
        result = retriever.search(a.query, ctx.scope, top_k=4)
        if not result.chunks:
            return {"results": [], "message": "Brak pasujących fragmentów dokumentacji."}
        return {"results": [{"doc_id": c.doc_id, "title": c.title, "section": c.section, "text": c.body}
                            for c in result.chunks]}

    tools = [
        Tool("list_warehouses", ListWarehouses, lambda a, ctx: repo.list_warehouses()),
        Tool("search_products", SearchProducts, lambda a, ctx: repo.find_products(a.query)),
        Tool("get_stock_level", GetStockLevel, lambda a, ctx: repo.get_stock_level(a.sku, a.warehouse_code)),
        Tool("get_location_occupancy", GetLocationOccupancy,
             lambda a, ctx: repo.get_location_occupancy(a.warehouse_code, a.zone_code, a.location_type)),
        Tool("get_order_status", GetOrderStatus,
             lambda a, ctx: repo.get_order_status(a.order_number, a.include_lines)),
        Tool("find_orders", FindOrders,
             lambda a, ctx: repo.find_orders(a.status, a.warehouse_code, a.priority, a.due_before, a.limit)),
        Tool("get_inbound_deliveries", GetInboundDeliveries,
             lambda a, ctx: repo.get_inbound_deliveries(a.warehouse_code, a.date_from, a.date_to, a.status)),
        Tool("search_procedures", SearchProcedures, search_procedures),
    ]
    return {t.name: t for t in tools}


# Wykonywanie wywołań narzędzi z zabezpieczeniami


@dataclass
class ToolCallRecord:
    """Ślad jednego wywołania — trafia do odpowiedzi API, logów i ewaluacji (tool-call accuracy)."""

    name: str
    arguments: dict[str, Any]
    status: Literal["ok", "invalid_args", "unknown_tool", "timeout", "error"]
    latency_ms: int
    result_preview: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class ToolExecutor:
    MAX_RESULT_CHARS = 12_000  # zbyt duży wynik ucinamy — chroni okno kontekstu i budżet

    def __init__(self, tools: dict[str, Tool], timeout_s: float) -> None:
        self.tools = tools
        self.timeout_s = timeout_s
        # Pula wątków pozwala przerwać CZEKANIE na narzędzie po timeoucie.
        # (Samo zapytanie SQL przerwie dodatkowo statement_timeout w bazie.)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool")

    def execute(self, name: str, raw_arguments: str, ctx: ToolContext) -> tuple[str, ToolCallRecord]:
        """Waliduje argumenty, uruchamia narzędzie i zwraca (JSON dla modelu, rekord do logów)."""
        started = time.perf_counter()

        def finish(status: Any, payload: Any, args: dict[str, Any]) -> tuple[str, ToolCallRecord]:
            content = json.dumps(payload, ensure_ascii=False, default=str)
            if len(content) > self.MAX_RESULT_CHARS:
                content = content[: self.MAX_RESULT_CHARS] + '…"(wynik ucięty — zawęź zapytanie)"'
            ms = int((time.perf_counter() - started) * 1000)
            TOOL_CALLS.labels(name if name in self.tools else "unknown", status).inc()
            TOOL_LATENCY.labels(name if name in self.tools else "unknown").observe(ms / 1000)
            log.info("tool_call", tool=name, status=status, ms=ms, arguments=args)
            return content, ToolCallRecord(name=name, arguments=args, status=status, latency_ms=ms,
                                           result_preview=content[:300])

        try:
            args_dict = json.loads(raw_arguments or "{}")
        except json.JSONDecodeError:
            args_dict = {"_raw": raw_arguments}

        tool = self.tools.get(name)
        if tool is None:
            return finish("unknown_tool", {"error": f"Nieznane narzędzie '{name}'. Dostępne: {sorted(self.tools)}"},
                          args_dict)
        try:
            # Usuwamy wartości null, żeby zadziałały wartości domyślne z modelu Pydantic.
            args = tool.args_model.model_validate({k: v for k, v in args_dict.items() if v is not None})
        except ValidationError as exc:
            # Błąd walidacji ODSYŁAMY modelowi — zwykle poprawia argumenty w następnym kroku.
            errors = [{"field": ".".join(map(str, e["loc"])), "error": e["msg"]} for e in exc.errors()]
            return finish("invalid_args", {"error": "Niepoprawne argumenty", "details": errors}, args_dict)

        with traced(f"tool.{name}", arguments=json.dumps(args_dict, ensure_ascii=False)):
            # copy_context: wątek narzędzia "dziedziczy" trace_id, licznik kosztów itp.
            ctx_copy = contextvars.copy_context()
            future = self._pool.submit(ctx_copy.run, tool.run, args, ctx)
            try:
                result = future.result(timeout=self.timeout_s)
            except FutureTimeout:
                return finish("timeout", {"error": f"Narzędzie nie odpowiedziało w {self.timeout_s:.0f} s."}, args_dict)
            except Exception as exc:
                log.exception("tool_failed", tool=name)
                return finish("error", {"error": f"Błąd narzędzia: {type(exc).__name__}"}, args_dict)
        return finish("ok", result, args_dict)
