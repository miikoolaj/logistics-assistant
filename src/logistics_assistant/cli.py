"""Komendy terminala: `logistics <komenda>` (Typer + Rich).

    logistics setup            baza: schemat + dane przykładowe + rola read-only, potem indeks RAG
    logistics db setup         tylko baza danych
    logistics ingest           tylko indeks RAG (przyrostowo; --force = wszystko od nowa)
    logistics chat             rozmowa z asystentem w terminalu
    logistics ask "pytanie"    jedno pytanie (np. do skryptów; --json = surowa odpowiedź)
    logistics api              serwer REST API + czat w przeglądarce (http://localhost:8000)
    logistics worker           worker zadań w tle (RabbitMQ)
    logistics mcp [--http]     serwer MCP (stdio albo HTTP)
    logistics eval             ewaluacja na golden datasecie
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from logistics_assistant.config import PROJECT_ROOT, get_settings
from logistics_assistant.observability import setup as setup_observability

app = typer.Typer(help="Asystent AI dla magazynu (WMS).", no_args_is_help=True, add_completion=False)
db_app = typer.Typer(help="Zarządzanie bazą danych.", no_args_is_help=True)
app.add_typer(db_app, name="db")
console = Console()

Role = Literal["operator", "kierownik"]


# --- baza i indeks ---
@db_app.command("setup")
def db_setup() -> None:
    """Tworzy schemat od nowa, ładuje przykładowe dane i tworzy rolę tylko do odczytu."""
    from logistics_assistant.db.admin import create_schema, ensure_readonly_role
    from logistics_assistant.db.engine import create_admin_engine
    from logistics_assistant.db.seed import seed_database

    settings = get_settings()
    setup_observability(settings)
    engine = create_admin_engine(settings)
    with console.status("Tworzę schemat i ładuję dane…"):
        create_schema(engine, settings)
        counts = seed_database(engine)
        ensure_readonly_role(engine, settings.database_url_readonly)
    table = Table("Tabela", "Wiersze", title="Załadowane dane")
    for name, n in counts.items():
        table.add_row(name, str(n))
    console.print(table)


@app.command()
def ingest(force: Annotated[bool, typer.Option(help="Przelicz wszystkie dokumenty od nowa")] = False) -> None:
    """Indeksuje dokumenty z data/procedures (chunking + embeddingi + pgvector)."""
    from logistics_assistant.db.engine import create_admin_engine
    from logistics_assistant.llm import LLMClient, UsageTracker, current_usage
    from logistics_assistant.rag.ingest import ingest_documents

    settings = get_settings()
    setup_observability(settings)
    tracker = UsageTracker()
    current_usage.set(tracker)
    with console.status("Indeksuję dokumenty…"):
        report = ingest_documents(settings, LLMClient(settings), create_admin_engine(settings), force=force)
    console.print(f"[green]Gotowe.[/] Nowe: {len(report.added)}, zmienione: {len(report.updated)}, "
                  f"bez zmian: {len(report.unchanged)}, usunięte: {len(report.deleted)}; "
                  f"fragmentów zapisanych: {report.chunks_written}; koszt: ${tracker.total_cost_usd:.5f}")


@app.command()
def setup() -> None:
    """Wszystko naraz: baza danych + indeks RAG (pierwsze uruchomienie projektu)."""
    db_setup()
    ingest(force=False)


# --- rozmowa ---
def _print_response(r: object, show_details: bool) -> None:
    from logistics_assistant.assistant import AssistantResponse

    assert isinstance(r, AssistantResponse)
    console.print(Panel(Markdown(r.answer), title="Asystent", border_style="cyan"))
    tokens = r.usage.get("prompt_tokens", 0) + r.usage.get("completion_tokens", 0)
    meta = (f"intencja: {r.intent}/{r.complexity or '-'} · model: {r.model or '-'} · "
            f"{r.latency_ms / 1000:.1f} s · {tokens} tok. · ${r.usage.get('cost_usd', 0):.4f}"
            + (" · [bold]z cache[/]" if r.cached else ""))
    console.print(f"[dim]{meta}[/]")
    if show_details:
        for t in r.tool_calls:
            console.print(f"[dim]  🔧 {t['name']}({json.dumps(t['arguments'], ensure_ascii=False)}) → "
                          f"{t['status']} ({t['latency_ms']} ms)[/]")
        for d in r.retrieved:
            if "doc_id" in d:
                console.print(f"[dim]  📄 {d['doc_id']} / {d['section']} (wektor #{d['vector_rank']}, "
                              f"BM25 #{d['bm25_rank']}, reranker {d['rerank_score']})[/]")
        if r.sources:
            console.print(f"[dim]  źródła: {', '.join(r.sources)}[/]")
        console.print(f"[dim]  trace_id: {r.trace_id}[/]")


@app.command()
def chat(
    role: Annotated[str, typer.Option(help="operator albo kierownik")] = "kierownik",
    warehouse: Annotated[str | None, typer.Option(help="Domyślny magazyn: KRK1, WRO1, PRG1")] = None,
    details: Annotated[bool, typer.Option(help="Pokazuj narzędzia i fragmenty dokumentów")] = True,
) -> None:
    """Interaktywna rozmowa w terminalu. Komendy: /nowa — nowa rozmowa, /koniec — wyjście."""
    import uuid

    from logistics_assistant.services import build_services

    services = build_services()
    session = uuid.uuid4().hex
    console.print(Panel("Asystent kierownika zmiany (WMS). Zadaj pytanie o stany, lokacje, zamówienia, dostawy "
                        "lub procedury.\nKomendy: [bold]/nowa[/] — nowa rozmowa, [bold]/koniec[/] — wyjście.",
                        border_style="green"))
    while True:
        try:
            question = console.input("[bold green]Ty>[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            continue
        if question in ("/koniec", "/exit", "/quit"):
            break
        if question == "/nowa":
            session = uuid.uuid4().hex
            console.print("[dim]Nowa rozmowa.[/]")
            continue
        with console.status("Myślę…"):
            response = services.assistant.ask(question, session_id=session, user_role=_role(role),
                                              warehouse=warehouse)
        _print_response(response, details)


@app.command()
def ask(
    question: str,
    role: Annotated[str, typer.Option(help="operator albo kierownik")] = "kierownik",
    warehouse: Annotated[str | None, typer.Option()] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Wypisz pełną odpowiedź jako JSON")] = False,
) -> None:
    """Zadaje jedno pytanie i wypisuje odpowiedź."""
    from logistics_assistant.services import build_services

    response = build_services().assistant.ask(question, user_role=_role(role), warehouse=warehouse)
    if as_json:
        print(response.model_dump_json(indent=2))
    else:
        _print_response(response, show_details=True)


def _role(value: str) -> Role:
    if value not in ("operator", "kierownik"):
        raise typer.BadParameter("rola musi być 'operator' albo 'kierownik'")
    return value  # type: ignore[return-value]


# --- serwery ---
@app.command()
def api(host: str = "127.0.0.1", port: int = 8000,
        reload: Annotated[bool, typer.Option(help="Restart po zmianie kodu (tryb deweloperski)")] = False) -> None:
    """Uruchamia REST API i czat w przeglądarce."""
    import uvicorn

    console.print(f"Czat: [link]http://{host}:{port}[/]   Dokumentacja API: [link]http://{host}:{port}/docs[/]")
    uvicorn.run("logistics_assistant.api.main:app", host=host, port=port, reload=reload, log_level="warning")


@app.command()
def worker() -> None:
    """Uruchamia workera zadań w tle (kolejka RabbitMQ)."""
    from logistics_assistant.jobs.handlers import build_handlers
    from logistics_assistant.jobs.status import RedisJobStatusStore
    from logistics_assistant.jobs.worker import Worker
    from logistics_assistant.services import connect_redis

    settings = get_settings()
    setup_observability(settings)
    redis_client = connect_redis(settings)
    if redis_client is None:
        console.print("[red]Worker wymaga Redisa (statusy zadań). Uruchom: docker compose up -d redis[/]")
        raise typer.Exit(1)
    Worker(settings, build_handlers(settings), RedisJobStatusStore(redis_client)).run()


@app.command()
def mcp(http: Annotated[bool, typer.Option(help="Transport HTTP zamiast stdio")] = False,
        host: str | None = None, port: int | None = None) -> None:
    """Uruchamia serwer MCP z narzędziami WMS."""
    from logistics_assistant.mcp_server import run

    run(http=http, host=host, port=port)


# --- ewaluacja ---
@app.command("eval")
def evaluate(
    golden: Annotated[Path, typer.Option(help="Plik golden datasetu")] = PROJECT_ROOT / "eval" / "golden.jsonl",
    ids: Annotated[str | None, typer.Option(help="Tylko wybrane przypadki, np. D01,P02")] = None,
    limit: Annotated[int | None, typer.Option(help="Maksymalna liczba przypadków")] = None,
    concurrency: Annotated[int, typer.Option(help="Ile przypadków równolegle")] = 4,
    min_correctness: Annotated[float, typer.Option(help="Próg poprawności (bramka CI)")] = 0.8,
    baseline: Annotated[Path | None, typer.Option(help="Raport bazowy do porównania (regresja)")] = None,
    output: Annotated[Path, typer.Option(help="Katalog raportów")] = PROJECT_ROOT / "reports",
) -> None:
    """Uruchamia ewaluację, zapisuje raport JSON i sprawdza bramkę jakości."""
    import os

    from logistics_assistant.evaluation.runner import (
        Evaluator,
        check_gate,
        load_golden,
        markdown_summary,
        save_report,
    )
    from logistics_assistant.services import build_services

    # Cache semantyczny WYŁĄCZONY — mierzymy model i wyszukiwanie, a nie zawartość cache.
    settings = get_settings().model_copy(update={"semantic_cache_enabled": False})
    services = build_services(settings)
    cases = load_golden(golden)
    if ids:
        wanted = {i.strip() for i in ids.split(",")}
        cases = [c for c in cases if c.id in wanted]
    cases = cases[:limit] if limit else cases
    console.print(f"Ewaluacja {len(cases)} przypadków (sędzia: {settings.judge_model})…")

    with console.status("Odpowiadam i oceniam…"):
        report = Evaluator(services, services.llm, settings.judge_model).run(cases, concurrency=concurrency)
    path = save_report(report, output)

    table = Table("ID", "Kategoria", "Intencja", "Narzędzia", "Fakty", "Bezp.", "Ocena", "Czas", title="Wyniki")
    for r in report["results"]:
        def mark(v: bool | None) -> str:
            return "—" if v is None else ("[green]✓[/]" if v else "[red]✗[/]")
        table.add_row(r["id"], r["category"], mark(r["intent_ok"]), mark(r["tools_ok"]), mark(r["facts_ok"]),
                      mark(r["forbidden_ok"]), f"{'[green]' if r['judge_correct'] else '[red]'}{r['judge_score']}/5[/]",
                      f"{r['latency_ms'] / 1000:.1f}s")
    console.print(table)
    summary_md = markdown_summary(report)
    console.print(Markdown(summary_md))
    console.print(f"[dim]Raport: {path}[/]")
    if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):  # podsumowanie w GitHub Actions
        Path(step_summary).write_text("## Ewaluacja asystenta\n\n" + summary_md, encoding="utf-8")

    base = json.loads(baseline.read_text(encoding="utf-8")) if baseline and baseline.exists() else None
    problems = check_gate(report, min_correctness, base)
    if problems:
        for p in problems:
            console.print(f"[red]✗ {p}[/]")
        raise typer.Exit(1)
    console.print("[green]✓ Bramka jakości zaliczona.[/]")


def main() -> None:  # pragma: no cover
    sys.exit(app())
