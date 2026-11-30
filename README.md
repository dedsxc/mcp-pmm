# MCP PMM

MCP server for [Percona Monitoring and Management (PMM)](https://www.percona.com/software/database-tools/percona-monitoring-and-management).

Read-only access to the PMM API: inventory, advisors, backups, alerting templates, Query Analytics.

## Configuration

| Variable                | Description                                | Default            |
| ----------------------- | ------------------------------------------ | ------------------ |
| `PMM_URL`               | Base URL of PMM                            | `http://localhost` |
| `PMM_TOKEN`             | Grafana service account token (Bearer)     | required           |
| `PMM_TIMEOUT`           | HTTP timeout in seconds                    | `30`               |
| `PMM_VERIFY_SSL`        | Set to `false` to disable TLS verification | `true`             |
| `MCP_HOST` / `MCP_PORT` | Bind address for HTTP mode                 | `0.0.0.0` / `8000` |

Never commit the token. Pass it as an environment variable or a Kubernetes secret.

## Run

```bash
pip install .
export PMM_URL=https://pmm.example.com PMM_TOKEN=...
mcp-pmm        # stdio
mcp-pmm-http   # stateless streamable HTTP on :8000/mcp
```

SSE is not supported. Use `/mcp`.

## Container

```bash
docker build -f containers/mcp-pmm/Dockerfile -t mcp-pmm .
```

Runs as non-root (uid `10001`).

Images are published to `ghcr.io/dedsxc/mcp-pmm` by release-please.

## Tools

27 tools, all read-only (`readOnlyHint: true`).

`pmm_version`, `pmm_readiness`, `pmm_settings`, `pmm_check_updates`, `pmm_list_nodes`, `pmm_get_node`, `pmm_list_services`, `pmm_get_service`, `pmm_list_agents`, `pmm_get_agent`, `pmm_agent_logs`, `pmm_list_management_services`, `pmm_list_management_nodes`, `pmm_list_management_agents`, `pmm_list_advisors`, `pmm_list_advisor_checks`, `pmm_failed_advisor_checks`, `pmm_failed_services`, `pmm_list_backup_artifacts`, `pmm_list_scheduled_backups`, `pmm_list_backup_locations`, `pmm_list_restores`, `pmm_list_alert_templates`, `pmm_ha_status`, `pmm_qan_report`, `pmm_qan_query_example`, `pmm_qan_health`.

Ids: UUID or `pmm-server`. The PMM 2 form `/service_id/<uuid>` is also accepted.

`pmm_list_*` tools take `limit` (1-200, default 50) and `offset`.

They return `{total_count, offset, count, items, has_more, next_offset}`.

Responses are compact JSON, capped at 25000 characters.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
pytest
```

## License

MIT
