"""Funkcje wykonujące konkretne typy zadań w tle."""

from __future__ import annotations

from typing import Any

from logistics_assistant.config import Settings
from logistics_assistant.db.engine import create_admin_engine
from logistics_assistant.jobs.worker import JobHandler
from logistics_assistant.llm import LLMClient
from logistics_assistant.rag.ingest import ingest_documents

JOB_TYPES = ("reindex", "simulate_failure")


def build_handlers(settings: Settings) -> dict[str, JobHandler]:
    llm = LLMClient(settings)
    admin_engine = create_admin_engine(settings)

    def reindex(payload: dict[str, Any]) -> dict[str, Any]:
        """Reindeksacja bazy wiedzy RAG (przyrostowa; force=true przelicza wszystko)."""
        return ingest_documents(settings, llm, admin_engine, force=bool(payload.get("force", False))).as_dict()

    def simulate_failure(payload: dict[str, Any]) -> dict[str, Any]:
        """Zadanie demonstracyjne, które zawsze się nie udaje — pokazuje ponowienia i DLQ."""
        raise RuntimeError("Symulowana awaria (demonstracja ponowień i dead-letter queue)")

    return {"reindex": reindex, "simulate_failure": simulate_failure}
