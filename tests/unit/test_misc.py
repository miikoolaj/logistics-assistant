"""Prompty, koszty, router, dane przykładowe."""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest
from jinja2 import UndefinedError

from logistics_assistant.agent.router import RouteDecision, Router
from logistics_assistant.db.seed import generate
from logistics_assistant.llm import estimate_cost_usd
from logistics_assistant.prompts import prompt_version, render
from tests.conftest import FakeLLM, respond


def test_all_prompts_have_versions() -> None:
    for name in ("router.j2", "agent_system.j2", "rag_answer.j2", "rag_context.j2", "reranker.j2", "judge.j2",
                 "faithfulness.j2"):
        assert prompt_version(name) != "unknown"


def test_missing_prompt_variable_is_an_error() -> None:
    with pytest.raises(UndefinedError):
        render("judge.j2", question="q")  # brak reference i answer


def test_cost_estimation() -> None:
    # 1 mln tokenów wejścia gpt-5.6-luna = $0.20; połowa z cache = 0.5·0.20 + 0.5·0.02
    assert estimate_cost_usd("gpt-5.6-luna", 1_000_000, 0, 0) == pytest.approx(0.20)
    assert estimate_cost_usd("gpt-5.6-luna", 1_000_000, 500_000, 0) == pytest.approx(0.11)
    assert estimate_cost_usd("gpt-5.4-mini-2026-03-17", 0, 0, 1_000_000) == pytest.approx(4.50)
    assert estimate_cost_usd("nieznany-model", 1000, 0, 1000) == 0.0


def test_router_falls_back_when_model_returns_nothing() -> None:
    router = Router(FakeLLM(lambda call: respond(parsed=None)), "m")
    decision = router.route("Status 4471?")
    assert decision.intent == "data" and decision.standalone_question == "Status 4471?"


def test_router_passes_history() -> None:
    llm = FakeLLM(lambda call: respond(parsed=RouteDecision(intent="data", complexity="simple",
                                                            standalone_question="Strefa A w KRK1?", reply=None)))
    Router(llm, "m").route("A w strefie A?", [{"role": "user", "content": "Ile wolnych w strefie B KRK1?"},
                                              {"role": "assistant", "content": "37"}])
    content = llm.calls[0].messages[-1]["content"]
    assert "Ile wolnych w strefie B KRK1?" in content and "A w strefie A?" in content


# --- dane przykładowe: scenariusze z golden datasetu muszą być zawsze prawdziwe ---

@pytest.fixture(scope="module")
def rows() -> dict:
    return generate(date(2026, 10, 8))


def test_seed_is_deterministic(rows: dict) -> None:
    again = generate(date(2026, 10, 8))
    assert again["stock"] == rows["stock"]
    assert again["orders"] == rows["orders"]


def test_seed_scenario_krk1_zone_b(rows: dict) -> None:
    zone_id = next(z["zone_id"] for z in rows["zones"] if z["code"] == "B" and z["warehouse_id"] == 1)
    locations = [loc for loc in rows["locations"] if loc["zone_id"] == zone_id]
    with_stock = {s["location_id"] for s in rows["stock"]}
    free = [loc for loc in locations if loc["location_id"] not in with_stock and not loc["is_blocked"]]
    assert len(free) == 37
    assert sum(loc["is_blocked"] for loc in locations) == 3


def test_seed_scenario_order_4471(rows: dict) -> None:
    order = next(o for o in rows["orders"] if o["order_number"] == 4471)
    assert (order["status"], order["hold_reason"]) == ("wstrzymane", "BRAK_TOWARU")
    lines = [line for line in rows["order_lines"] if line["order_id"] == order["order_id"]]
    tv = next(line for line in lines if line["qty_ordered"] == 12)
    assert tv["qty_ordered"] - tv["qty_picked"] == 8


def test_seed_hold_reasons_in_krk1(rows: dict) -> None:
    held = [o["hold_reason"] for o in rows["orders"] if o["warehouse_id"] == 1 and o["status"] == "wstrzymane"]
    assert Counter(held) == {"BLOKADA_KREDYTOWA": 10, "WERYFIKACJA_ADRESU": 3, "BRAK_TOWARU": 1}
