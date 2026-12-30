"""REST API i prosty czat w przeglądarce (`logistics api`)."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.resources import files
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from logistics_assistant.assistant import AssistantResponse
from logistics_assistant.jobs.handlers import JOB_TYPES
from logistics_assistant.jobs.queue import JobPublisher, new_job
from logistics_assistant.jobs.status import InMemoryJobStatusStore, JobStatusStore, RedisJobStatusStore
from logistics_assistant.observability import current_trace_id, get_logger, traced
from logistics_assistant.services import Services, build_services

log = get_logger(__name__)


# --- modele żądań i odpowiedzi ---
class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000, examples=["Dlaczego zamówienie 4471 stoi?"])
    session_id: str | None = Field(default=None, max_length=64, description="Brak = nowa rozmowa")
    user_role: Literal["operator", "kierownik"] = "operator"
    warehouse: Literal["KRK1", "WRO1", "PRG1"] | None = None


class JobRequest(BaseModel):
    type: Literal["reindex", "simulate_failure"] = "reindex"
    payload: dict[str, Any] = Field(default_factory=dict, examples=[{"force": False}])


class JobAccepted(BaseModel):
    job_id: str
    status: str
    status_url: str


# --- aplikacja ---
def create_app(services: Services | None = None, publisher: Any | None = None,
               statuses: JobStatusStore | None = None) -> FastAPI:
    """Tworzy aplikację. W testach można wstrzyknąć atrapy usług (dependency injection)."""
    state: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        svc = services or build_services()
        state["services"] = svc
        state["publisher"] = publisher or JobPublisher(svc.settings)
        state["statuses"] = statuses or (RedisJobStatusStore(svc.redis) if svc.redis else InMemoryJobStatusStore())
        log.info("api_started")
        yield
        log.info("api_stopped")

    app = FastAPI(title="Logistics Assistant API", version="0.1.0", lifespan=lifespan,
                  description="Asystent AI dla magazynu: router, agent z narzędziami SQL, RAG, zadania w tle.")

    @app.middleware("http")
    async def tracing_middleware(request: Request, call_next: Any) -> Response:
        """Każde żądanie HTTP = span główny śladu + log z czasem trwania; trace_id wraca w nagłówku."""
        started = time.perf_counter()
        with traced(f"http {request.method} {request.url.path}", http_method=request.method):
            response: Response = await call_next(request)
            response.headers["X-Trace-Id"] = current_trace_id() or uuid.uuid4().hex
        if request.url.path not in ("/health", "/metrics"):
            log.info("http_request", method=request.method, path=request.url.path, status=response.status_code,
                     ms=int((time.perf_counter() - started) * 1000))
        return response

    # --- strona czatu ---
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> str:
        return (files("logistics_assistant.api") / "static" / "index.html").read_text(encoding="utf-8")

    # --- zdrowie i metryki ---
    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", tags=["ops"])
    def ready() -> JSONResponse:
        svc: Services = state["services"]
        checks: dict[str, str] = {}
        try:
            svc.repo.ping()
            checks["database"] = "ok"
        except Exception as exc:
            checks["database"] = f"error: {type(exc).__name__}"
        if svc.redis is not None:
            try:
                svc.redis.ping()
                checks["redis"] = "ok"
            except Exception as exc:
                checks["redis"] = f"error: {type(exc).__name__}"
        else:
            checks["redis"] = "disabled (pamięć procesu)"
        ok = all(not v.startswith("error") for v in checks.values())
        return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks},
                            status_code=200 if ok else 503)

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # --- czat ---
    @app.post("/v1/chat", response_model=AssistantResponse, tags=["chat"])
    def chat(req: ChatRequest) -> AssistantResponse:
        # Endpoint synchroniczny (def, nie async def): FastAPI uruchamia go w puli wątków,
        # więc długie wywołanie modelu nie blokuje obsługi innych żądań.
        svc: Services = state["services"]
        return svc.assistant.ask(req.message, session_id=req.session_id, user_role=req.user_role,
                                 warehouse=req.warehouse)

    @app.delete("/v1/chat/{session_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["chat"])
    def reset_chat(session_id: str) -> Response:
        state["services"].assistant.history.clear(session_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # --- zadania w tle ---
    @app.post("/v1/jobs", status_code=status.HTTP_202_ACCEPTED, response_model=JobAccepted, tags=["jobs"])
    def submit_job(req: JobRequest) -> JobAccepted:
        if req.type not in JOB_TYPES:
            raise HTTPException(400, f"Nieznany typ zadania: {req.type}")
        job = new_job(req.type, req.payload)
        statuses_store: JobStatusStore = state["statuses"]
        statuses_store.create(job)
        try:
            state["publisher"].submit(job)
        except Exception as exc:
            statuses_store.update(job["job_id"], status="failed", error=f"Kolejka niedostępna: {type(exc).__name__}")
            raise HTTPException(503, "Kolejka zadań (RabbitMQ) jest niedostępna") from exc
        return JobAccepted(job_id=job["job_id"], status="queued", status_url=f"/v1/jobs/{job['job_id']}")

    @app.get("/v1/jobs/{job_id}", tags=["jobs"])
    def job_status(job_id: str) -> dict[str, Any]:
        data = state["statuses"].get(job_id)
        if data is None:
            raise HTTPException(404, "Nie ma takiego zadania")
        return dict(data)

    return app
