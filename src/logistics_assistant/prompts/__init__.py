"""Szablony promptów (Jinja2). Numer wersji z nagłówka szablonu trafia do logów i raportów ewaluacji."""

from __future__ import annotations

import re
from functools import lru_cache
from importlib.resources import files
from typing import Any

from jinja2 import Environment, StrictUndefined, Template

# StrictUndefined: brak zmiennej w render() = błąd (a nie cicho pusty tekst w prompcie).
_env = Environment(undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=False)
_VERSION_RE = re.compile(r"\{#\s*version:\s*([\w.\-]+)\s*#\}")


@lru_cache
def _source(name: str) -> str:
    return (files("logistics_assistant.prompts") / name).read_text(encoding="utf-8")


@lru_cache
def _template(name: str) -> Template:
    return _env.from_string(_source(name))


def render(name: str, **variables: Any) -> str:
    """Wypełnia szablon zmiennymi i zwraca gotowy tekst promptu."""
    return _template(name).render(**variables).strip()


def prompt_version(name: str) -> str:
    """Zwraca wersję szablonu zapisaną w komentarzu `{# version: X #}`."""
    match = _VERSION_RE.search(_source(name))
    return match.group(1) if match else "unknown"
