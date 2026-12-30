"""Router: klasyfikuje pytanie, ocenia złożoność (wybór modelu agenta)
i przepisuje pytania uzupełniające tak, by były zrozumiałe bez historii.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from logistics_assistant.llm import LLM
from logistics_assistant.observability import get_logger
from logistics_assistant.prompts import prompt_version, render

log = get_logger(__name__)

Intent = Literal["data", "procedure", "smalltalk", "out_of_scope"]
Complexity = Literal["simple", "complex"]


class RouteDecision(BaseModel):
    """Structured output routera."""

    intent: Intent
    complexity: Complexity
    standalone_question: str = Field(description="Pytanie przepisane tak, by było zrozumiałe bez historii")
    reply: str | None = Field(description="Odpowiedź tylko dla smalltalk/out_of_scope, inaczej null")


def _format_history(history: Sequence[dict[str, str]], max_chars: int = 600) -> str:
    """Skraca historię do postaci tekstowej dla routera (router nie potrzebuje całych odpowiedzi)."""
    lines = []
    for msg in history:
        who = "Użytkownik" if msg["role"] == "user" else "Asystent"
        content = msg["content"].replace("\n", " ")
        lines.append(f"{who}: {content[:max_chars]}")
    return "\n".join(lines)


class Router:
    def __init__(self, llm: LLM, model: str) -> None:
        self.llm = llm
        self.model = model

    def route(self, question: str, history: Sequence[dict[str, str]] = ()) -> RouteDecision:
        user_content = (
            (f"Historia rozmowy (od najstarszej):\n{_format_history(history)}\n\n" if history else "")
            + f"Nowe pytanie użytkownika:\n<<<\n{question}\n>>>"
        )
        response = self.llm.parse(
            model=self.model,
            messages=[{"role": "system", "content": render("router.j2")},
                      {"role": "user", "content": user_content}],
            response_format=RouteDecision,
            operation="router",
            prompt_cache_key=prompt_version("router.j2"),
        )
        decision: RouteDecision | None = response.choices[0].message.parsed
        if decision is None:
            # Bezpieczny wariant domyślny: agent poradzi sobie z każdym pytaniem o pracę magazynu.
            decision = RouteDecision(intent="data", complexity="complex", standalone_question=question, reply=None)
        if not decision.standalone_question.strip():
            decision.standalone_question = question
        log.info("route_decision", intent=decision.intent, complexity=decision.complexity,
                 standalone=decision.standalone_question[:150], prompt_version=prompt_version("router.j2"))
        return decision
