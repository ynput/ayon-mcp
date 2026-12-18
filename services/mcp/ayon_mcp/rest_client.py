"""Shared REST client for OpenAPI-backed MCP tools."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlsplit

import httpx2

from .client import (
    AS_APPLICATION_HEADER,
    get_global_ayon_api_key,
    get_global_ayon_as_user,
    get_global_ayon_delegated_to,
    get_global_ayon_public_url,
)

_REST_CLIENT: RestApiClient | None = None

# AYON address reachable from the users' machines, when ``AYON_SERVER_URL``
# is an internal one (e.g. a service talking to ``http://server:5000``).
PUBLIC_URL_ENV = "AYON_MCP_PUBLIC_URL"

# ``POST /api/actions/execute`` needs more than the other endpoints: AYON
# refuses it without an ``Authorization`` header, whose token it hands to
# the action, and builds launcher URIs from the ``Referer``.
ACTION_EXECUTE_PATH = "/api/actions/execute"

# Sent as that token when acting as another user (tunnel mode). The key is
# then the service user's: an action calling AYON with it would act as the
# service user, not the caller, and without the limits of an application.
# This value authenticates nobody, so such a call fails instead.
NO_ACTION_TOKEN = "ApiKey not-available-when-acting-as-another-user"  # ruff: ignore[hardcoded-password-string]


def server_origin(url: str | None) -> str | None:
    """Return ``scheme://host[:port]`` of an http(s) URL.

    Args:
        url: URL to reduce, or ``None``.

    Returns:
        The origin, or ``None`` for an empty or non-http(s) URL.

    """
    if not url:
        return None
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def _is_action_execute(path: str) -> bool:
    return urlsplit(path).path.rstrip("/").endswith(ACTION_EXECUTE_PATH)


class RestApiClient:
    """Wrapped shared HTTP client for direct server endpoint interaction."""

    def __init__(self, base_url: str):
        """Initialize the RestApiClient with base URL."""
        self.http_client = httpx2.AsyncClient(
            base_url=base_url,
            timeout=30.0,
        )

    def public_url(self) -> str:
        """Return the AYON address the users' machines can reach.

        ``AYON_MCP_PUBLIC_URL`` when set, else the address the MCP client
        called in tunnel mode, else the address this client talks to.

        Returns:
            ``scheme://host[:port]`` of the AYON server.

        """
        return (
            server_origin(os.getenv(PUBLIC_URL_ENV))
            or server_origin(get_global_ayon_public_url())
            or server_origin(str(self.http_client.base_url))
            or str(self.http_client.base_url).rstrip("/")
        )

    def _add_action_headers(self, headers: httpx2.Headers, path: str) -> None:
        """Add what ``POST /api/actions/execute`` needs on top of the key.

        AYON still authenticates by ``x-api-key`` (it takes precedence),
        so ``x-as-user`` and ``x-as-application`` keep applying. The
        ``Authorization`` token is handed to the action, so it carries the
        key only when the key is the caller's own; see ``NO_ACTION_TOKEN``.
        """
        if not _is_action_execute(path):
            return
        if get_global_ayon_as_user() is None:
            headers["authorization"] = f"ApiKey {get_global_ayon_api_key()}"
        else:
            headers["authorization"] = NO_ACTION_TOKEN
        headers["referer"] = self.public_url()

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self.http_client.aclose()

    async def request(  # ruff: ignore[too-many-parameters]
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,  # ruff: ignore[any-type]
        data: Any | None = None,  # ruff: ignore[any-type]
        headers: dict[str, str] | None = None,
        timeout: float | None = None,  # ruff: ignore[async-function-with-timeout]
    ) -> Any:  # ruff: ignore[any-type]
        """Send a request and return parsed JSON when possible.

        Args:
            method: HTTP method (GET, POST, etc.)
            path: URL path for the request.
            params: Query parameters for the request.
            json: JSON body for the request.
            data: Raw body for the request.
            headers: Additional headers for the request.
            timeout: Seconds to wait instead of the client's default.

        Returns:
            Parsed JSON response if content type is application/json,
            otherwise raw text or None.

        """
        # Case-insensitive, so a caller's ``X-As-Application`` is replaced.
        request_headers = httpx2.Headers(headers)
        if "x-api-key" not in request_headers:
            request_headers["x-api-key"] = get_global_ayon_api_key()
        if (as_user := get_global_ayon_as_user()) is not None:
            request_headers.setdefault("x-as-user", as_user)
        request_headers.pop(AS_APPLICATION_HEADER, None)
        if (application := get_global_ayon_delegated_to()) is not None:
            request_headers[AS_APPLICATION_HEADER] = application
        self._add_action_headers(request_headers, path)

        response = await self.http_client.request(
            method=method.upper(),
            url=path,
            params=params,
            json=json,
            data=data,
            headers=request_headers,
            timeout=(
                httpx2.USE_CLIENT_DEFAULT if timeout is None else timeout
            ),
        )
        response.raise_for_status()

        content_type = (response.headers.get("content-type") or "").lower()
        if "application/json" in content_type:
            return response.json()
        if response.text:
            return response.text
        return None

    async def forward(self, request: httpx2.Request) -> httpx2.Response:
        """Send a prepared request as the current caller.

        Credentials always come from the caller's context, replacing any
        the request already carries. The timeout is this client's too, not
        one the request got from whichever client built it.

        Args:
            request: The prepared request.

        Returns:
            The response, with its body not read yet.

        """
        request.headers["x-api-key"] = get_global_ayon_api_key()
        request.headers.pop("x-as-user", None)
        request.headers.pop(AS_APPLICATION_HEADER, None)
        if (as_user := get_global_ayon_as_user()) is not None:
            request.headers["x-as-user"] = as_user
        if (application := get_global_ayon_delegated_to()) is not None:
            request.headers[AS_APPLICATION_HEADER] = application
        self._add_action_headers(request.headers, request.url.path)
        request.extensions["timeout"] = self.http_client.timeout.as_dict()
        return await self.http_client.send(request, stream=True)


def set_global_rest_client(client: RestApiClient | None) -> None:
    """Set process-global RestApiClient used by OpenAPI REST tools."""
    global _REST_CLIENT  # ruff: ignore[global-statement]
    _REST_CLIENT = client


def get_global_rest_client() -> RestApiClient:
    """Get the configured RestApiClient for OpenAPI REST tools.

    Returns:
        RestApiClient: The global RestApiClient instance.

    Raises:
        RuntimeError: If the RestApiClient has not been initialized yet.

    """
    if _REST_CLIENT is None:
        msg = (
            "REST API client has not been initialized yet. "
            "Call set_global_rest_client() during application startup."
        )
        raise RuntimeError(msg)
    return _REST_CLIENT
