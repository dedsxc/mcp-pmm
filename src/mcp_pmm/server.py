"""MCP server implementation for the PMM API using FastMCP (read-only tools)."""

import json
import logging
import os
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .client import (
    InvalidIdError,
    PMMAPIError,
    PMMAuthenticationError,
    PMMClient,
    PMMNotFoundError,
    PMMPermissionError,
    validate_id,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("mcp-pmm")

CHARACTER_LIMIT = 25000

mcp = FastMCP("pmm_mcp")

# Every tool only reads PMM state. QAN tools use POST but are read-only queries.
READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

Limit = Annotated[int, Field(ge=1, le=200, description="Max items to return (1-200)")]
Offset = Annotated[int, Field(ge=0, description="Number of items to skip")]

_client: PMMClient | None = None


def get_client() -> PMMClient:
    """Get or create PMM client instance."""
    global _client
    if _client is None:
        _client = PMMClient()
    return _client


def tool(fn):
    """Register a read-only tool."""
    return mcp.tool(annotations=READ_ONLY)(fn)


def _dumps(data: Any) -> str:
    return json.dumps(data, separators=(",", ":"), default=str, ensure_ascii=False)


def _truncate(text: str) -> str:
    """Cut a response that exceeds CHARACTER_LIMIT and say so."""
    if len(text) <= CHARACTER_LIMIT:
        return text
    note = (
        f"\n[truncated: response is {len(text)} chars, limit is {CHARACTER_LIMIT}. "
        "Use limit/offset or narrower filters.]"
    )
    return text[: CHARACTER_LIMIT - len(note)] + note


def _items(data: Any) -> list | None:
    """Extract the list of items from a PMM list response.

    One list key ({"services": [...]}) is returned as is. Several list keys
    grouped by type ({"mysql": [...], "postgresql": [...]}) are flattened and
    each item gets a "type" field.
    """
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return None
    lists = {k: v for k, v in data.items() if isinstance(v, list)}
    if not lists:
        return None if data else []
    if len(lists) == 1:
        return next(iter(lists.values()))
    flat = []
    for kind, values in lists.items():
        for item in values:
            flat.append({"type": kind, **item} if isinstance(item, dict) else item)
    return flat


def _paginate(data: Any, limit: int, offset: int) -> str:
    items = _items(data)
    if items is None:
        return _truncate(_dumps(data))
    total = len(items)
    page = items[offset : offset + limit]
    out = {"total_count": total, "offset": offset, "count": len(page), "items": page}
    # Shrink the page until it fits, so the result stays valid JSON.
    while len(_dumps(out)) > CHARACTER_LIMIT and len(page) > 1:
        page = page[: len(page) // 2]
        out.update(
            count=len(page),
            items=page,
            truncated=True,
            truncation_message=(
                f"Page reduced to {len(page)} items to stay under {CHARACTER_LIMIT} chars. "
                "Use next_offset to continue."
            ),
        )
    next_offset = offset + len(page)
    out["has_more"] = next_offset < total
    out["next_offset"] = next_offset if next_offset < total else None
    return _truncate(_dumps(out))


async def _fetch(coro) -> Any:
    """Await a client call and map errors to actionable tool errors."""
    try:
        return await coro
    except PMMAuthenticationError as e:
        raise ToolError(f"Not authenticated: {e}") from e
    except PMMPermissionError as e:
        raise ToolError(f"Forbidden: {e}") from e
    except PMMNotFoundError as e:
        raise ToolError(str(e)) from e
    except PMMAPIError as e:
        raise ToolError(f"PMM error: {e} {e.details or ''}".strip()) from e
    except Exception as e:
        logger.exception("Unexpected error")
        raise ToolError(f"Unexpected error: {type(e).__name__}") from e


async def _get(path: str, params: dict | None = None) -> str:
    return _truncate(_dumps(await _fetch(get_client().get(path, params))))


async def _list(path: str, limit: int, offset: int, params: dict | None = None) -> str:
    return _paginate(await _fetch(get_client().get(path, params)), limit, offset)


def _id(value: str, kind: str) -> str:
    try:
        return validate_id(value, kind)
    except InvalidIdError as e:
        raise ToolError(str(e)) from e


# ── Server ───────────────────────────────────────────────────


@tool
async def pmm_version() -> str:
    """Get the PMM server and managed versions."""
    return await _get("/v1/server/version")


@tool
async def pmm_readiness() -> str:
    """Check whether the PMM server is ready."""
    return await _get("/v1/server/readyz")


@tool
async def pmm_settings() -> str:
    """Get PMM server settings (read-only view)."""
    return await _get("/v1/server/settings/readonly")


@tool
async def pmm_check_updates() -> str:
    """Check whether a PMM update is available."""
    return await _get("/v1/server/updates")


# ── Inventory ────────────────────────────────────────────────


@tool
async def pmm_list_nodes(limit: Limit = 50, offset: Offset = 0) -> str:
    """List nodes registered in the PMM inventory (paginated, each item has a "type")."""
    return await _list("/v1/inventory/nodes", limit, offset)


@tool
async def pmm_get_node(
    node_id: Annotated[str, Field(description="Node id: UUID or 'pmm-server'")],
) -> str:
    """Get a node by id."""
    return await _get(f"/v1/inventory/nodes/{_id(node_id, 'node_id')}")


@tool
async def pmm_list_services(limit: Limit = 50, offset: Offset = 0) -> str:
    """List monitored services (MySQL, PostgreSQL, MongoDB...), paginated, with a "type"."""
    return await _list("/v1/inventory/services", limit, offset)


@tool
async def pmm_get_service(
    service_id: Annotated[str, Field(description="Service id (UUID)")],
) -> str:
    """Get a service by id."""
    return await _get(f"/v1/inventory/services/{_id(service_id, 'service_id')}")


@tool
async def pmm_list_agents(limit: Limit = 50, offset: Offset = 0) -> str:
    """List agents registered in the PMM inventory (paginated, each item has a "type")."""
    return await _list("/v1/inventory/agents", limit, offset)


@tool
async def pmm_get_agent(
    agent_id: Annotated[str, Field(description="Agent id: UUID or 'pmm-server'")],
) -> str:
    """Get an agent by id."""
    return await _get(f"/v1/inventory/agents/{_id(agent_id, 'agent_id')}")


@tool
async def pmm_agent_logs(
    agent_id: Annotated[str, Field(description="Agent id: UUID or 'pmm-server'")],
    limit: Annotated[int, Field(ge=1, le=1000, description="Max log lines (1-1000)")] = 100,
) -> str:
    """Get the recent logs of an agent."""
    return await _get(f"/v1/inventory/agents/{_id(agent_id, 'agent_id')}/logs", {"limit": limit})


@tool
async def pmm_list_management_services(limit: Limit = 50, offset: Offset = 0) -> str:
    """List services with their status, agents and node (management view, paginated)."""
    return await _list("/v1/management/services", limit, offset)


@tool
async def pmm_list_management_nodes(limit: Limit = 50, offset: Offset = 0) -> str:
    """List nodes with their status and agents (management view, paginated)."""
    return await _list("/v1/management/nodes", limit, offset)


@tool
async def pmm_list_management_agents(
    service_id: Annotated[str, Field(description="Service id to list agents for")] = "",
    node_id: Annotated[str, Field(description="Node id to list agents for")] = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> str:
    """List agents with their status (management view, paginated).

    Exactly one of service_id or node_id is required by PMM.
    """
    if bool(service_id) == bool(node_id):
        raise ToolError("Provide exactly one of service_id or node_id")
    if service_id:
        params = {"service_id": _id(service_id, "service_id")}
    else:
        params = {"node_id": _id(node_id, "node_id")}
    return await _list("/v1/management/agents", limit, offset, params)


# ── Advisors ─────────────────────────────────────────────────


@tool
async def pmm_list_advisors(limit: Limit = 50, offset: Offset = 0) -> str:
    """List available advisors (paginated)."""
    return await _list("/v1/advisors", limit, offset)


@tool
async def pmm_list_advisor_checks(limit: Limit = 50, offset: Offset = 0) -> str:
    """List advisor checks (paginated)."""
    return await _list("/v1/advisors/checks", limit, offset)


@tool
async def pmm_failed_advisor_checks(
    service_id: Annotated[str, Field(description="Service id (UUID)")],
) -> str:
    """Get the failed advisor checks of a service."""
    return await _get("/v1/advisors/checks/failed", {"service_id": _id(service_id, "service_id")})


@tool
async def pmm_failed_services(limit: Limit = 50, offset: Offset = 0) -> str:
    """List services that have failed advisor checks (paginated)."""
    return await _list("/v1/advisors/failedServices", limit, offset)


# ── Backups & alerting ───────────────────────────────────────


@tool
async def pmm_list_backup_artifacts(limit: Limit = 50, offset: Offset = 0) -> str:
    """List backup artifacts (paginated)."""
    return await _list("/v1/backups/artifacts", limit, offset)


@tool
async def pmm_list_scheduled_backups(limit: Limit = 50, offset: Offset = 0) -> str:
    """List scheduled backups (paginated)."""
    return await _list("/v1/backups/scheduled", limit, offset)


@tool
async def pmm_list_backup_locations(limit: Limit = 50, offset: Offset = 0) -> str:
    """List backup locations (paginated)."""
    return await _list("/v1/backups/locations", limit, offset)


@tool
async def pmm_list_restores(limit: Limit = 50, offset: Offset = 0) -> str:
    """List restore history (paginated)."""
    return await _list("/v1/backups/restores", limit, offset)


@tool
async def pmm_list_alert_templates(limit: Limit = 50, offset: Offset = 0) -> str:
    """List alert rule templates (paginated)."""
    return await _list("/v1/alerting/templates", limit, offset)


@tool
async def pmm_ha_status() -> str:
    """Get the PMM high-availability status."""
    return await _get("/v1/ha/status")


# ── Query Analytics (QAN) ────────────────────────────────────


@tool
async def pmm_qan_report(
    period_start: Annotated[
        str, Field(description="Start time, RFC3339 (e.g. 2026-01-01T00:00:00Z)")
    ],
    period_end: Annotated[str, Field(description="End time, RFC3339")],
    group_by: Annotated[
        str, Field(description="Group by: queryid, service_name, database, schema, ...")
    ] = "queryid",
    order_by: Annotated[str, Field(description="Sort column, prefix - for descending")] = "-load",
    limit: Limit = 10,
    offset: Offset = 0,
) -> str:
    """Get the Query Analytics report (top queries) for a time range."""
    body = {
        "period_start_from": period_start,
        "period_start_to": period_end,
        "group_by": group_by,
        "order_by": order_by,
        "limit": limit,
        "offset": offset,
    }
    return _truncate(_dumps(await _fetch(get_client().post("/v1/qan/metrics:getReport", body))))


@tool
async def pmm_qan_query_example(
    filter_by: Annotated[str, Field(description="Value to filter on (e.g. the queryid)")],
    group_by: Annotated[str, Field(description="Dimension of filter_by (e.g. queryid)")],
    period_start: Annotated[str, Field(description="Start time, RFC3339")],
    period_end: Annotated[str, Field(description="End time, RFC3339")],
    limit: Annotated[int, Field(ge=1, le=50, description="Number of examples (1-50)")] = 5,
) -> str:
    """Get example queries for a Query Analytics entry."""
    body = {
        "filter_by": filter_by,
        "group_by": group_by,
        "period_start_from": period_start,
        "period_start_to": period_end,
        "limit": limit,
    }
    return _truncate(_dumps(await _fetch(get_client().post("/v1/qan/query:getExample", body))))


@tool
async def pmm_qan_health() -> str:
    """Check the Query Analytics health."""
    return await _get("/v1/qan/health")


# ── Server entry points ─────────────────────────────────────


def main():
    """Entry point for mcp-pmm command (stdio mode)."""
    logger.info("Starting MCP server in stdio mode")
    mcp.run()


def main_http():
    """Entry point for mcp-pmm-http (stateless streamable HTTP on /mcp)."""
    host = os.getenv("MCP_HOST", "0.0.0.0")
    port = int(os.getenv("MCP_PORT", "8000"))
    logger.info("Starting MCP server in streamable HTTP mode on %s:%s/mcp", host, port)
    mcp.run(
        transport="http",
        host=host,
        port=port,
        path="/mcp",
        stateless_http=True,
        json_response=True,
    )
