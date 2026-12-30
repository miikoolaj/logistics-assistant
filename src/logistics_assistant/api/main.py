"""Punkt wejścia dla uvicorn: `uvicorn logistics_assistant.api.main:app`."""

from logistics_assistant.api.app import create_app

app = create_app()
