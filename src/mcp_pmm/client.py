"""Async HTTP client for the PMM API (read-only)."""

import logging
import os
import re
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

# PMM 3 ids are UUIDs; built-in objects use short names (e.g. "pmm-server").
# PMM 2 style ids ("/service_id/<uuid>") are accepted and normalized.
_LEGACY_PREFIX = re.compile(r"^/(?:node|service|agent)_id/")
_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


class PMMAPIError(Exception):
    """Base exception for PMM API errors."""

    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.details = details


class PMMAuthenticationError(PMMAPIError):
    """Authentication error (missing or invalid token)."""


class PMMPermissionError(PMMAPIError):
    """The token is valid but its role is not allowed to call this endpoint."""


class PMMNotFoundError(PMMAPIError):
    """The requested object does not exist."""


class InvalidIdError(ValueError):
    """An id does not match the PMM id format."""


def validate_id(value: str, kind: str = "id") -> str:
    """Validate a PMM id and return it URL-encoded for use as a path segment.

    Accepts a UUID, a built-in name such as "pmm-server", or the PMM 2 form
    "/<kind>_id/<uuid>". Rejects anything that could change the request path
    ("/", "..", "?", "#", "%", whitespace).
    """
    raw = (value or "").strip()
    raw = _LEGACY_PREFIX.sub("", raw, count=1)
    if not _ID_PATTERN.fullmatch(raw):
        raise InvalidIdError(
            f"Invalid {kind}: {value!r}. Expected a PMM id such as a UUID "
            f"(e.g. 'b1f3c2a0-...') or 'pmm-server'. Use the matching pmm_list_* tool to find it."
        )
    return quote(raw, safe="")


class PMMClient:
    """Client for the PMM API.

    Configuration (environment variables):
        PMM_URL: Base URL of PMM (default: http://localhost)
        PMM_TOKEN: Grafana service account token (Bearer)
        PMM_TIMEOUT: HTTP timeout in seconds (default: 30)
        PMM_VERIFY_SSL: set to "false" to disable TLS verification
    """

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = os.getenv("PMM_URL", "http://localhost").rstrip("/")
        self._token = os.getenv("PMM_TOKEN")
        self._timeout = float(os.getenv("PMM_TIMEOUT", "30"))
        self._verify = os.getenv("PMM_VERIFY_SSL", "true").lower() != "false"
        self._transport = transport

    async def _request(
        self, method: str, path: str, params: dict | None = None, json: dict | None = None
    ) -> Any:
        if not self._token:
            raise PMMAuthenticationError("PMM_TOKEN is not set")
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self._timeout,
                verify=self._verify,
                transport=self._transport,
            ) as http:
                resp = await http.request(
                    method,
                    path,
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {self._token}"},
                )
        except httpx.TimeoutException as e:
            raise PMMAPIError("Request to PMM timed out. Retry or raise PMM_TIMEOUT.") from e
        except httpx.HTTPError as e:
            raise PMMAPIError(f"Request to PMM failed: {type(e).__name__}") from e
        if resp.status_code == 401:
            raise PMMAuthenticationError("PMM rejected the token (HTTP 401). Check PMM_TOKEN.")
        if resp.status_code == 403:
            raise PMMPermissionError("Token role is not allowed to call this endpoint (HTTP 403)")
        if resp.status_code == 404:
            raise PMMNotFoundError("Not found (HTTP 404). Check the id with a pmm_list_* tool.")
        if resp.status_code >= 400:
            raise PMMAPIError(f"PMM returned HTTP {resp.status_code}", resp.text[:500])
        if not resp.content:
            return {}
        return resp.json()

    async def get(self, path: str, params: dict | None = None) -> Any:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, json: dict | None = None) -> Any:
        """POST used only for read-only PMM query endpoints (QAN)."""
        return await self._request("POST", path, json=json or {})
