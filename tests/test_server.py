import json

import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from mcp_pmm import server
from mcp_pmm.client import InvalidIdError, PMMClient, validate_id

PMM = "http://pmm.test"
UUID = "6c6a1a9f-2b1e-4b8a-9d3c-0f1e2d3c4b5a"


@pytest.fixture(autouse=True)
def pmm_env(monkeypatch):
    monkeypatch.setenv("PMM_URL", PMM)
    monkeypatch.setenv("PMM_TOKEN", "test-token")
    server._client = PMMClient()
    yield
    server._client = None


async def test_tools_list_and_annotations():
    async with Client(server.mcp) as c:
        tools = await c.list_tools()
    assert len(tools) == 27
    for t in tools:
        assert t.name.startswith("pmm_"), t.name
        a = t.annotations
        assert a.readOnlyHint is True and a.destructiveHint is False
        assert a.idempotentHint is True and a.openWorldHint is True


@pytest.mark.parametrize(
    "bad", ["../x", "..", "a/b", "x?y=1", "x#y", "%2e%2e", "a b", "", "/service_id/../x"]
)
def test_validate_id_rejects(bad):
    with pytest.raises(InvalidIdError):
        validate_id(bad)


def test_validate_id_accepts():
    assert validate_id(UUID) == UUID
    assert validate_id(f"/service_id/{UUID}") == UUID
    assert validate_id("pmm-server") == "pmm-server"


@respx.mock
async def test_get_service_rejects_traversal_without_http_call():
    route = respx.get(url__startswith=PMM)
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="Invalid service_id"):
            await c.call_tool("pmm_get_service", {"service_id": "../../server/settings"})
    assert not route.called


@respx.mock
async def test_pagination_has_more():
    respx.get(f"{PMM}/v1/inventory/services").mock(
        return_value=httpx.Response(
            200,
            json={
                "mysql": [{"service_id": str(i)} for i in range(3)],
                "postgresql": [{"service_id": "p"}],
            },
        )
    )
    async with Client(server.mcp) as c:
        res = await c.call_tool("pmm_list_services", {"limit": 2, "offset": 1})
    data = json.loads(res.content[0].text)
    assert data["total_count"] == 4 and data["count"] == 2
    assert data["has_more"] is True and data["next_offset"] == 3
    assert data["items"][0]["type"] == "mysql"


async def test_limit_bounds():
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError):
            await c.call_tool("pmm_list_nodes", {"limit": 500})


def test_truncation():
    out = server._truncate("x" * (server.CHARACTER_LIMIT * 2))
    assert len(out) <= server.CHARACTER_LIMIT
    assert "truncated" in out


def test_paginate_shrinks_large_page():
    items = [{"blob": "y" * 1000} for _ in range(100)]
    out = server._paginate({"items": items}, 100, 0)
    data = json.loads(out)
    assert len(out) <= server.CHARACTER_LIMIT
    assert data["truncated"] is True and data["has_more"] is True
    assert data["next_offset"] == data["count"]


@respx.mock
async def test_error_mapping_401():
    respx.get(f"{PMM}/v1/server/version").mock(return_value=httpx.Response(401))
    async with Client(server.mcp) as c:
        with pytest.raises(ToolError, match="Not authenticated"):
            await c.call_tool("pmm_version", {})


@respx.mock
async def test_get_service_url_and_token():
    route = respx.get(f"{PMM}/v1/inventory/services/{UUID}").mock(
        return_value=httpx.Response(200, json={"mysql": {"service_id": UUID}})
    )
    async with Client(server.mcp) as c:
        res = await c.call_tool("pmm_get_service", {"service_id": f"/service_id/{UUID}"})
    assert route.called
    assert route.calls[0].request.headers["Authorization"] == "Bearer test-token"
    assert "\n" not in res.content[0].text
