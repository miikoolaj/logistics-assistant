"""REST API na atrapach usług (FastAPI TestClient — bez uruchamiania serwera)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from logistics_assistant.api.app import create_app
from logistics_assistant.assistant import AssistantResponse
from logistics_assistant.jobs.status import InMemoryJobStatusStore


class FakeAssistant:
    def __init__(self) -> None:
        self.history = SimpleNamespace(clear=lambda session_id: None)
        self.questions: list[tuple[str, str, str | None]] = []

    def ask(self, question: str, *, session_id: str | None, user_role: str, warehouse: str | None) -> AssistantResponse:
        self.questions.append((question, user_role, warehouse))
        return AssistantResponse(answer="37 wolnych lokacji", session_id=session_id or "new", trace_id="t",
                                 intent="data")


class FakePublisher:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    def submit(self, job: dict[str, Any]) -> None:
        self.jobs.append(job)


@pytest.fixture
def client() -> Any:
    services = SimpleNamespace(assistant=FakeAssistant(), repo=SimpleNamespace(ping=lambda: True), redis=None,
                               settings=None)
    publisher = FakePublisher()
    app = create_app(services=services, publisher=publisher, statuses=InMemoryJobStatusStore())  # type: ignore[arg-type]
    with TestClient(app) as c:
        c.services, c.publisher = services, publisher  # type: ignore[attr-defined]
        yield c


def test_health_and_ready(client: Any) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    ready = client.get("/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"


def test_chat(client: Any) -> None:
    r = client.post("/v1/chat", json={"message": "Ile wolnych lokacji?", "user_role": "kierownik",
                                      "warehouse": "KRK1"})
    assert r.status_code == 200
    assert r.json()["answer"] == "37 wolnych lokacji"
    assert r.headers["X-Trace-Id"]
    assert client.services.assistant.questions == [("Ile wolnych lokacji?", "kierownik", "KRK1")]


@pytest.mark.parametrize("payload", [
    {"message": ""},                                      # puste pytanie
    {"message": "x", "user_role": "admin"},               # nieznana rola
    {"message": "x", "warehouse": "XXX9"},                # nieznany magazyn
])
def test_chat_validation(client: Any, payload: dict[str, Any]) -> None:
    assert client.post("/v1/chat", json=payload).status_code == 422


def test_job_submit_returns_202_and_status(client: Any) -> None:
    r = client.post("/v1/jobs", json={"type": "reindex"})
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    assert client.publisher.jobs[0]["job_id"] == job_id
    assert client.get(f"/v1/jobs/{job_id}").json()["status"] == "queued"
    assert client.get("/v1/jobs/nie-ma").status_code == 404


def test_metrics_endpoint(client: Any) -> None:
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "logistics_chat_requests_total" in r.text
