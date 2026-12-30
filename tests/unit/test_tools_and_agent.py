"""Narzędzia (walidacja, timeouty, maskowanie) i pętla agenta — na atrapach."""

from __future__ import annotations

import json
import time
from typing import Any

from logistics_assistant.agent.agent import Agent, AgentAnswer
from logistics_assistant.agent.tools import ToolContext, ToolExecutor, build_tools
from logistics_assistant.rag.retriever import AccessScope
from tests.conftest import Call, FakeLLM, respond

CTX = ToolContext(scope=AccessScope.for_user("operator"))


class FakeRepo:
    """Repozytorium bez bazy danych — zwraca przygotowane dane."""

    def __init__(self, delay_s: float = 0.0) -> None:
        self.delay_s = delay_s
        self.calls: list[tuple[str, Any]] = []

    def get_order_status(self, order_number: int, include_lines: bool = True) -> dict[str, Any]:
        time.sleep(self.delay_s)
        self.calls.append(("get_order_status", (order_number, include_lines)))
        return {"found": True, "order": {"order_number": order_number, "status": "wysłane"},
                "shipment": {"driver_name": "Tomasz Wiśniewski", "driver_phone": "+48 601 234 567"}}

    def find_orders(self, *args: Any) -> dict[str, Any]:
        self.calls.append(("find_orders", args))
        return {"total_count": 0, "orders": []}

    def list_warehouses(self) -> list[dict[str, Any]]:
        return [{"code": "KRK1"}]


def executor(repo: Any = None, timeout_s: float = 2.0) -> ToolExecutor:
    return ToolExecutor(build_tools(repo or FakeRepo(), retriever=None), timeout_s=timeout_s)


# --- ToolExecutor ---

def test_valid_call_returns_result_with_masked_pii() -> None:
    content, record = executor().execute("get_order_status", json.dumps({"order_number": 4472}), CTX)
    assert record.status == "ok"
    data = json.loads(content)
    assert data["shipment"] == {"driver_name": "T. W.", "driver_phone": "+48 *** *** 567"}
    assert "Wiśniewski" not in content


def test_null_arguments_use_defaults() -> None:
    repo = FakeRepo()
    executor(repo).execute("get_order_status", json.dumps({"order_number": 1, "include_lines": None}), CTX)
    assert repo.calls == [("get_order_status", (1, True))]


def test_invalid_arguments_are_reported_back_to_model() -> None:
    repo = FakeRepo()
    content, record = executor(repo).execute("get_order_status", json.dumps({"order_number": -5}), CTX)
    assert record.status == "invalid_args"
    assert json.loads(content)["details"][0]["field"] == "order_number"
    assert repo.calls == []  # baza NIE została odpytana


def test_extra_arguments_are_rejected() -> None:
    _, record = executor().execute("list_warehouses", json.dumps({"sql": "DROP TABLE x"}), CTX)
    assert record.status == "invalid_args"


def test_wrong_enum_value_is_rejected() -> None:
    _, record = executor().execute("find_orders", json.dumps({"status": "zgubione"}), CTX)
    assert record.status == "invalid_args"


def test_unknown_tool() -> None:
    content, record = executor().execute("drop_database", "{}", CTX)
    assert record.status == "unknown_tool"
    assert "Dostępne" in json.loads(content)["error"]


def test_tool_timeout() -> None:
    _, record = executor(FakeRepo(delay_s=1.0), timeout_s=0.1).execute(
        "get_order_status", json.dumps({"order_number": 1}), CTX)
    assert record.status == "timeout"


def test_tool_schemas_are_strict() -> None:
    for tool in build_tools(FakeRepo(), None).values():  # type: ignore[arg-type]
        schema = tool.openai_schema()["function"]
        assert schema["strict"] is True
        assert schema["parameters"]["additionalProperties"] is False


# --- pętla agenta ---

def make_agent(llm: FakeLLM, max_steps: int = 5) -> Agent:
    tools = build_tools(FakeRepo(), retriever=None)  # type: ignore[arg-type]
    return Agent(llm, tools, ToolExecutor(tools, timeout_s=2), max_steps=max_steps)


def test_agent_calls_tool_then_answers() -> None:
    def responder(call: Call) -> Any:
        tool_results = [m for m in call.messages if m["role"] == "tool"]
        if not tool_results:
            return respond(tool_calls=[("get_order_status", {"order_number": 4472, "include_lines": False})])
        assert "T. W." in tool_results[0]["content"]  # model widzi tylko zamaskowane dane
        return respond(parsed=AgentAnswer(answer="Zamówienie 4472 wysłane.", sources=["get_order_status"]))

    llm = FakeLLM(responder)
    result = make_agent(llm).run("Status 4472?", model="m", ctx=CTX, user_role="operator", warehouse=None)
    assert result.answer == "Zamówienie 4472 wysłane."
    assert result.steps == 2
    assert [t.name for t in result.tool_calls] == ["get_order_status"]
    # Historia wiadomości: wywołanie narzędzia asystenta jest przed wynikiem narzędzia.
    roles = [m["role"] for m in llm.calls[-1].messages]
    assert roles[-2:] == ["assistant", "tool"]


def test_agent_stops_after_max_steps_and_forces_answer() -> None:
    def responder(call: Call) -> Any:
        if call.kwargs.get("tool_choice") == "none":
            return respond(parsed=AgentAnswer(answer="Nie udało się ustalić.", sources=[]))
        return respond(tool_calls=[("list_warehouses", {})])  # model "zapętla się"

    llm = FakeLLM(responder)
    result = make_agent(llm, max_steps=3).run("?", model="m", ctx=CTX, user_role="operator", warehouse=None)
    assert result.stop_reason == "max_steps"
    assert len(result.tool_calls) == 3
    assert llm.operations() == ["agent", "agent", "agent", "agent_final"]


def test_agent_handles_refusal() -> None:
    llm = FakeLLM(lambda call: respond(refusal="Nie mogę pomóc."))
    result = make_agent(llm).run("?", model="m", ctx=CTX, user_role="operator", warehouse=None)
    assert result.stop_reason == "refusal"
    assert result.answer == "Nie mogę pomóc."


def test_system_prompt_contains_context() -> None:
    prompt = make_agent(FakeLLM()).system_prompt("kierownik", "KRK1")
    assert "Domyślny magazyn użytkownika: KRK1" in prompt
    assert "TRYBIE ODCZYTU" in prompt
