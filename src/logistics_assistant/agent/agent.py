"""Pętla agenta: model i narzędzia na zmianę, najwyżej `max_steps` rund.

Po wyczerpaniu limitu model dostaje zakaz narzędzi i odpowiada z tego, co zebrał.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from logistics_assistant.agent.tools import Tool, ToolCallRecord, ToolContext, ToolExecutor
from logistics_assistant.llm import LLM
from logistics_assistant.observability import get_logger, traced
from logistics_assistant.prompts import prompt_version, render

log = get_logger(__name__)

_WEEKDAYS = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]


class AgentAnswer(BaseModel):
    """Structured output agenta (odpowiedź końcowa)."""

    answer: str = Field(description="Odpowiedź dla użytkownika po polsku w Markdown")
    sources: list[str] = Field(description="Użyte narzędzia i identyfikatory dokumentów (np. SOP-03)")


@dataclass
class AgentResult:
    answer: str
    sources: list[str]
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    steps: int = 0
    stop_reason: str = "answer"  # answer | max_steps | refusal


class Agent:
    def __init__(self, llm: LLM, tools: dict[str, Tool], executor: ToolExecutor, max_steps: int) -> None:
        self.llm = llm
        self.tools = tools
        self.executor = executor
        self.max_steps = max_steps
        self._tool_schemas = [t.openai_schema() for t in tools.values()]

    def system_prompt(self, user_role: str, warehouse: str | None, today: date | None = None) -> str:
        today = today or date.today()
        return render("agent_system.j2", today=today.isoformat(), weekday=_WEEKDAYS[today.weekday()],
                      user_role=user_role, warehouse=warehouse)

    def run(self, question: str, *, model: str, ctx: ToolContext, user_role: str,
            warehouse: str | None, history: Sequence[dict[str, str]] = ()) -> AgentResult:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt(user_role, warehouse)},
            *history,
            {"role": "user", "content": question},
        ]
        records: list[ToolCallRecord] = []

        with traced("agent.run", model=model, prompt_version=prompt_version("agent_system.j2")) as span:
            for step in range(1, self.max_steps + 1):
                started = time.perf_counter()
                response = self.llm.parse(
                    model=model, messages=messages, response_format=AgentAnswer, tools=self._tool_schemas,
                    operation="agent", prompt_cache_key=prompt_version("agent_system.j2"),
                )
                message = response.choices[0].message
                log.debug("agent_step", step=step, tool_calls=len(message.tool_calls or []),
                          ms=int((time.perf_counter() - started) * 1000))

                if message.tool_calls:
                    # Odpowiedź modelu z prośbą o narzędzia MUSI trafić do historii przed wynikami.
                    messages.append({
                        "role": "assistant",
                        "content": message.content,
                        "tool_calls": [
                            {"id": tc.id, "type": "function",
                             "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                            for tc in message.tool_calls
                        ],
                    })
                    for tc in message.tool_calls:
                        content, record = self.executor.execute(tc.function.name, tc.function.arguments, ctx)
                        records.append(record)
                        messages.append({"role": "tool", "tool_call_id": tc.id, "content": content})
                    continue

                span.set_attribute("agent.steps", step)
                if message.refusal:
                    return AgentResult(answer=message.refusal, sources=[], tool_calls=records, steps=step,
                                       stop_reason="refusal")
                parsed: AgentAnswer | None = message.parsed
                if parsed is not None:
                    return AgentResult(answer=parsed.answer, sources=_dedupe(parsed.sources),
                                       tool_calls=records, steps=step)
                return AgentResult(answer=message.content or "", sources=[], tool_calls=records, steps=step)

            # Limit kroków wyczerpany: ostatnie wywołanie z zakazem narzędzi — model musi odpowiedzieć.
            log.warning("agent_max_steps", steps=self.max_steps)
            span.set_attribute("agent.steps", self.max_steps)
            messages.append({
                "role": "system",
                "content": "Osiągnięto limit kroków. Odpowiedz teraz na podstawie zebranych danych; "
                           "jeśli czegoś nie udało się ustalić, napisz to wprost.",
            })
            response = self.llm.parse(model=model, messages=messages, response_format=AgentAnswer,
                                      tools=self._tool_schemas, tool_choice="none", operation="agent_final")
            final: AgentAnswer | None = response.choices[0].message.parsed
            return AgentResult(
                answer=final.answer if final else "Nie udało się ustalić odpowiedzi w dozwolonej liczbie kroków.",
                sources=_dedupe(final.sources) if final else [],
                tool_calls=records,
                steps=self.max_steps,
                stop_reason="max_steps",
            )


def _dedupe(items: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(i.strip() for i in items if i.strip()))
