"""Serwer MCP testowany "w procesie" — klient MCP łączy się z obiektem serwera bez sieci."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import anyio
from mcp import Client

from logistics_assistant.agent.tools import build_tools
from logistics_assistant.config import Settings
from logistics_assistant.mcp_server import BearerAuthMiddleware, create_mcp_server
from tests.unit.test_tools_and_agent import FakeRepo


class RepoWithProducts(FakeRepo):
    def get_product(self, sku: str) -> dict[str, Any] | None:
        return {"sku": sku, "name": "Pralka testowa"} if sku == "AGD-PRL-0007" else None


def make_server(settings: Settings) -> Any:
    repo = RepoWithProducts()
    services = SimpleNamespace(settings=settings, repo=repo, tools=build_tools(repo, None),  # type: ignore[arg-type]
                               retriever=SimpleNamespace(engine=None))
    return create_mcp_server(services)  # type: ignore[arg-type]


def test_mcp_lists_read_only_tools_with_schemas(settings: Settings) -> None:
    async def scenario() -> None:
        async with Client(make_server(settings)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert "get_order_status" in tools and "search_procedures" in tools
            tool = tools["get_order_status"]
            assert tool.annotations is not None and tool.annotations.read_only_hint is True
            assert tool.input_schema["required"] == ["order_number"]
            assert tool.input_schema["properties"]["order_number"]["minimum"] == 1

    anyio.run(scenario)


def test_mcp_tool_call_masks_pii_and_validates(settings: Settings) -> None:
    async def scenario() -> None:
        async with Client(make_server(settings)) as client:
            result = await client.call_tool("get_order_status", {"order_number": 4472})
            data = json.loads(result.content[0].text)  # type: ignore[union-attr]
            assert data["shipment"]["driver_name"] == "T. W."
            invalid = await client.call_tool("get_order_status", {"order_number": 0})
            assert invalid.is_error

    anyio.run(scenario)


def test_mcp_resource_template(settings: Settings) -> None:
    async def scenario() -> None:
        async with Client(make_server(settings)) as client:
            result = await client.read_resource("wms://products/AGD-PRL-0007")
            assert json.loads(result.contents[0].text)["name"] == "Pralka testowa"  # type: ignore[union-attr]

    anyio.run(scenario)


def test_bearer_auth_middleware_rejects_missing_token() -> None:
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    inner = Starlette(routes=[Route("/mcp", lambda request: PlainTextResponse("ok"), methods=["POST"])])
    client = TestClient(BearerAuthMiddleware(inner, "sekret"))
    assert client.post("/mcp").status_code == 401
    assert client.post("/mcp", headers={"Authorization": "Bearer zly"}).status_code == 401
    assert client.post("/mcp", headers={"Authorization": "Bearer sekret"}).text == "ok"
