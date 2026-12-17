"""Shared REST client for OpenAPI-backed MCP tools."""

from __future__ import annotations

from typing import Any

import httpx2

from .client import (
    AS_APPLICATION_HEADER,
    get_global_ayon_api_key,
    get_global_ayon_as_user,
    get_global_ayon_delegated_to,
)

_REST_CLIENT: RestApiClient | None = None


class RestApiClient:
    """Wrapped shared HTTP client for direct server endpoint interaction."""

    def __init__(self, base_url: str):
        """Initialize the RestApiClient with base URL."""
        self.http_client = httpx2.AsyncClient(
            base_url=base_url,
            timeout=30.0,
        )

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
    ) -> Any:  # ruff: ignore[any-type]
        """Send a request and return parsed JSON when possible.

        Args:
            method: HTTP method (GET, POST, etc.)
            path: URL path for the request.
            params: Query parameters for the request.
            json: JSON body for the request.
            data: Raw body for the request.
            headers: Additional headers for the request.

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

        response = await self.http_client.request(
            method=method.upper(),
            url=path,
            params=params,
            json=json,
            data=data,
            headers=request_headers,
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
