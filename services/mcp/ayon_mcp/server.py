"""Command line entrypoint for the AYON MCP server."""

from __future__ import annotations

import asyncio
import logging
import os
from collections import OrderedDict
from typing import TYPE_CHECKING, AsyncIterator

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.lifespan import lifespan
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext

from .addon_discovery import AddonCatalog
from .client import get_ayon_api, set_global_ayon_client
from .guardrails import read_only_enabled
from .instructions import (
    INSTRUCTIONS,
    OPENAPI_INSTRUCTIONS,
    READ_ONLY_INSTRUCTIONS,
)
from .metrics import TokenMetrics
from .openapi_tools import load_rest_tools, rest_tool_of
from .rest_client import RestApiClient, set_global_rest_client
from .rest_policy import admin_tools_enabled
from .tool_discovery import (
    create_discovery_tools,
    drop_admin_tools,
    drop_mutating_tools,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    import ayon_api
    import mcp.types as mcp_types
    from fastmcp.tools import ToolResult


def _authenticate_ayon_client(
    base_url: str,
    api_key: str,
    *,
    application: str | None = None,
    as_user: str | None = None,
) -> ayon_api.ServerAPI:
    """Create and validate an AYON client.

    Returns:
        Authenticated ``ServerAPI`` instance.

    Raises:
        ToolError: If creating or configuring the client fails.

    """
    try:
        client = (
            get_ayon_api(base_url, api_key)
            if as_user is None and application is None
            else get_ayon_api(base_url, api_key, application)
        )
        if as_user is not None:
            # Raises ValueError if the key is not a service user's key.
            client.set_default_service_username(as_user)
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(str(exc) or type(exc).__name__) from exc
    return client


class RemoteApiKeyMiddleware(Middleware):
    """Resolve AYON API key from request headers for remote tool calls."""

    def __init__(self, base_url: str):
        """Initialize the middleware with the base URL.

        Args:
            base_url: The base URL of the AYON server.

        """
        self._base_url = base_url

    async def on_call_tool(
        self,
        context: MiddlewareContext[mcp_types.CallToolRequestParams],
        call_next: CallNext[mcp_types.CallToolRequestParams, object],
    ) -> ToolResult:
        """Inject request-scoped AYON client based on ``x-api-key`` header.

        Args:
            context: The middleware context for the current request.
            call_next: The next middleware or tool handler to call.

        Returns:
            The result of the next middleware or tool handler.

        Raises:
            ToolError: If the ``x-api-key`` header is missing or invalid.

        """
        from .client import (
            set_global_ayon_api_key,
            set_global_ayon_as_user,
            set_global_ayon_delegated_to,
            set_global_ayon_public_url,
        )

        headers = get_http_headers()
        request_api_key = (headers.get("x-api-key") or "").strip()
        if not request_api_key:
            msg = (
                "Missing required 'x-api-key' header in remote mode. "
                "Provide a valid AYON API key with each MCP request."
            )
            raise ToolError(msg)

        # Validating the key is a blocking HTTP call - keep it off the loop.
        client = await asyncio.to_thread(
            _authenticate_ayon_client, self._base_url, request_api_key
        )
        set_global_ayon_api_key(request_api_key)
        set_global_ayon_as_user(None)
        set_global_ayon_delegated_to(None)
        set_global_ayon_public_url(None)
        set_global_ayon_client(client)
        return await call_next(context)  # ty: ignore[invalid-return-type]


class ServiceUserMiddleware(Middleware):
    """Act as the user the AYON server authenticated (tunnel mode).

    Behind the tunnel the AYON server has already authenticated the caller
    and passes only the user name in ``USER_HEADER``. Tool calls then use
    the service's own API key with ``x-as-user``, so the caller's
    permissions apply and the caller's credentials never leave the server.
    For an application acting as the user the server also passes its
    client id in ``DELEGATED_HEADER``. Requests to AYON then name it in
    ``x-as-application``, so AYON limits them like the application itself.

    Only safe behind the tunnel: the server drops ``USER_HEADER`` and
    ``DELEGATED_HEADER`` from client requests. Never use it on a directly
    reachable HTTP port.
    """

    def __init__(
        self, base_url: str, service_api_key: str, max_clients: int = 128
    ):
        """Initialize the middleware.

        Args:
            base_url: The base URL of the AYON server.
            service_api_key: API key of an AYON service user.
            max_clients: Number of per-user AYON clients to keep.

        """
        self._base_url = base_url
        self._api_key = service_api_key
        self._max_clients = max_clients
        # Keyed by user and the application acting as the user, if any.
        self._clients: OrderedDict[
            tuple[str, str | None], ayon_api.ServerAPI
        ] = OrderedDict()

    def _new_client(
        self, user_name: str, application: str | None
    ) -> ayon_api.ServerAPI:
        return _authenticate_ayon_client(
            self._base_url,
            self._api_key,
            application=application,
            as_user=user_name,
        )

    async def _client_for(
        self, user_name: str, application: str | None = None
    ) -> ayon_api.ServerAPI:
        key = (user_name, application)
        client = self._clients.get(key)
        if client is None:
            # Blocking HTTP calls run in a thread; the cache itself is only
            # touched on the event loop.
            client = await asyncio.to_thread(
                self._new_client, user_name, application
            )
            self._clients[key] = client
            while len(self._clients) > self._max_clients:
                self._clients.popitem(last=False)
        else:
            self._clients.move_to_end(key)
        return client

    async def on_call_tool(
        self,
        context: MiddlewareContext[mcp_types.CallToolRequestParams],
        call_next: CallNext[mcp_types.CallToolRequestParams, object],
    ) -> ToolResult:
        """Inject an AYON client acting as the authenticated user.

        Args:
            context: The middleware context for the current request.
            call_next: The next middleware or tool handler to call.

        Returns:
            The result of the next middleware or tool handler.

        Raises:
            ToolError: If the request carries no user name or authentication
                fails.

        """
        from .client import (
            set_global_ayon_api_key,
            set_global_ayon_as_user,
            set_global_ayon_delegated_to,
            set_global_ayon_public_url,
        )
        from .tunnel_protocol import (
            DELEGATED_HEADER,
            SERVER_URL_HEADER,
            USER_HEADER,
        )

        headers = get_http_headers(include_all=True)
        user_name = (headers.get(USER_HEADER) or "").strip()
        if not user_name:
            msg = (
                f"Missing '{USER_HEADER}' header. In tunnel mode requests "
                "must come through the MCP addon's endpoint on the AYON "
                "server."
            )
            raise ToolError(msg)

        set_global_ayon_api_key(self._api_key)
        set_global_ayon_as_user(user_name)
        # Set by the server for an application acting as the user.
        application = (headers.get(DELEGATED_HEADER) or "").strip() or None
        set_global_ayon_delegated_to(application)
        # Where the MCP client reached AYON; absent with an older addon.
        set_global_ayon_public_url(
            (headers.get(SERVER_URL_HEADER) or "").strip() or None
        )
        set_global_ayon_client(await self._client_for(user_name, application))
        return await call_next(context)  # ty: ignore[invalid-return-type]


class StaticApiKeyMiddleware(Middleware):
    """Use one configured AYON API key for local tool calls."""

    def __init__(self, base_url: str, api_key: str):
        """Initialize the middleware with the base URL and API key.

        Args:
            base_url: The base URL of the AYON server.
            api_key: The AYON API key for local tool calls.

        """
        self._base_url = base_url
        self._api_key = api_key
        self._client = None

    async def on_call_tool(
        self,
        context: MiddlewareContext[mcp_types.CallToolRequestParams],
        call_next: CallNext[mcp_types.CallToolRequestParams, object],
    ) -> ToolResult:
        """Inject a lazily initialized AYON client for local mode.

        Args:
            context: The middleware context for the current request.
            call_next: The next middleware or tool handler to call.

        Returns:
            The result of the next middleware or tool handler.

        """
        from .client import (
            set_global_ayon_api_key,
            set_global_ayon_as_user,
            set_global_ayon_delegated_to,
            set_global_ayon_public_url,
        )

        if self._client is None:
            self._client = _authenticate_ayon_client(
                self._base_url, self._api_key
            )
        set_global_ayon_api_key(self._api_key)
        set_global_ayon_as_user(None)
        set_global_ayon_delegated_to(None)
        set_global_ayon_public_url(None)
        set_global_ayon_client(self._client)
        return await call_next(context)  # ty: ignore[invalid-return-type]


def register_tools(server: FastMCP, tools: Iterable[Callable]) -> None:
    """Registers a sequence of callable tools with the FastMCP instance."""
    for tool in tools:
        rest_tool = rest_tool_of(tool)
        if rest_tool is not None:
            server.add_tool(rest_tool)
        else:
            server.tool()(tool)


def create_mcp_server(base_url: str, api_key: str) -> FastMCP:
    """Create the MCP server with the given AYON server URL.

    Args:
        base_url: AYON server URL (e.g. http://localhost:5000)
        api_key: AYON API key used to fetch the OpenAPI spec.

    Returns:
        FastMCP instance configured with the AYON OpenAPI spec.

    """
    @lifespan
    async def server_lifespan(_server: FastMCP) -> AsyncIterator[dict]:
        """FastMCP Lifespan manager to manage client state cleanly.

        Args:
            _server: FastMCP instance.

        Yields:
            A dictionary containing the shared ApiClient instance.

        """
        client = RestApiClient(
            base_url=base_url
        )
        try:
            set_global_rest_client(client)
            if addon_catalog is not None:
                # In the background: a slow AYON must not delay start.
                addon_catalog.start()
            # Pass to lifespan context
            yield {"api_client": client}
        finally:
            # Cleanup on shutdown
            if addon_catalog is not None:
                await addon_catalog.close()
            await client.close()
            set_global_rest_client(None)

    from . import tools as tools_module

    instructions = (
        OPENAPI_INSTRUCTIONS
        if tools_module.openapi_tools_enabled()
        else INSTRUCTIONS
    )

    tools = list(tools_module.ALL_TOOLS)
    if tools_module.openapi_tools_enabled():
        tools += load_rest_tools(
            base_url,
            api_key,
            reserved_names={tool.__name__ for tool in tools},
        )
    if not admin_tools_enabled():
        # Secrets, credentials, user/access management and server lifecycle
        # endpoints are opt-in - see rest_policy.ADMIN_PATTERNS.
        tools = drop_admin_tools(tools)
    if read_only_enabled():
        # Not registering mutating tools at all covers direct exposure mode
        # too, where calls never pass through AyonDynamicToolProvider.
        tools = drop_mutating_tools(tools)
        instructions = f"{instructions}\n{READ_ONLY_INSTRUCTIONS}"

    mcp = FastMCP(
        lifespan=server_lifespan,
        name="AYON MCP Server",
        instructions=instructions
    )

    # The lifespan above starts its first load.
    addon_catalog = _create_addon_catalog(
        base_url, api_key, tools_module.tool_exposure_mode()
    )
    if tools_module.tool_exposure_mode() == "direct":
        register_tools(mcp, tools)
    else:
        register_tools(
            mcp, create_discovery_tools(tools, addon_catalog=addon_catalog)
        )

    return mcp


def _create_addon_catalog(
    base_url: str, api_key: str, exposure_mode: str
) -> AddonCatalog | None:
    """Return the addon MCP tool catalog, or None when discovery is off.

    Returns:
        The catalog, not loaded yet; None when addon tools are disabled
        or cannot be exposed (direct exposure mode).

    """
    if not addon_tools_enabled():
        return None
    if exposure_mode == "direct":
        # Direct mode cannot expose addon tools, so skip the requests.
        logger.info(
            "Addon MCP tool discovery skipped: AYON_MCP_TOOL_EXPOSURE="
            "direct only exposes curated tools."
        )
        return None
    return AddonCatalog(
        base_url,
        api_key,
        variant=addon_tools_variant(),
        refresh_interval=addon_tools_refresh_interval(),
    )


def addon_tools_enabled() -> bool:
    """Return True if addon MCP tool discovery should run at startup."""
    value = (os.getenv("AYON_MCP_ENABLE_ADDON_TOOLS", "true") or "").strip()
    return value.lower() not in {"0", "false", "no", "off"}


def addon_tools_variant() -> str:
    """Return the bundle variant whose addon versions expose MCP tools.

    ``AYON_MCP_ADDON_VARIANT`` wins, then ``AYON_DEFAULT_SETTINGS_VARIANT``
    (the variant an AYON service runs on), then ``production``.
    """
    for name in ("AYON_MCP_ADDON_VARIANT", "AYON_DEFAULT_SETTINGS_VARIANT"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return "production"


def addon_tools_refresh_interval() -> float:
    """Return seconds between checks for changed addon versions.

    ``AYON_MCP_ADDON_REFRESH_SECONDS``, default 60; ``0`` disables the
    periodic check.
    """
    value = (os.getenv("AYON_MCP_ADDON_REFRESH_SECONDS") or "").strip()
    try:
        return max(float(value), 0.0) if value else 60.0
    except ValueError:
        logger.warning(
            "Invalid AYON_MCP_ADDON_REFRESH_SECONDS %r, using 60.", value
        )
        return 60.0


def create_remote_server(
    base_url: str, api_key: str, auth: Middleware | None = None
) -> FastMCP:
    """Create the MCP server for service mode.

    Args:
        base_url: AYON server URL (e.g. http://localhost:5000)
        api_key: AYON API key used for the OpenAPI sync.
        auth: Middleware resolving the AYON client per tool call;
            defaults to per-request API keys (``RemoteApiKeyMiddleware``).

    Returns:
        FastMCP instance with the remote-mode middleware installed.

    """
    mcp = create_mcp_server(
        base_url,
        api_key=api_key,
    )
    mcp.add_middleware(auth or RemoteApiKeyMiddleware(base_url))
    if os.getenv("AYON_MCP_OTEL_ENABLED", "false") == "true":
        mcp.add_middleware(TokenMetrics())
    return mcp


def run_tunnel(base_url: str, api_key: str) -> FastMCP:
    """Serve the MCP server through a WebSocket tunnel to the AYON server.

    The service connects out to the MCP addon on the AYON server
    (``/api/addons/mcp/{version}/ws``, see ``resolve_tunnel_url``), which
    exposes the MCP endpoint at ``/api/addons/mcp/{version}/mcp``; the
    server's ``/api/mcp`` redirects there for the production version.
    No port is opened, so no ingress or public IP is needed.

    The HTTP app runs stateless, so any request can be served by any
    service replica and no MCP session state has to survive reconnects.

    Tool calls act as the user the AYON server authenticated, using the
    service API key with ``x-as-user`` (see ``ServiceUserMiddleware``).

    Args:
        base_url: AYON server URL (e.g. http://localhost:5000)
        api_key: Service API key, used to fetch the OpenAPI spec, to
            authenticate the tunnel and to act as the calling users.

    Returns:
        FastMCP instance, once the tunnel loop stops.

    """
    from .tunnel import resolve_tunnel_url, serve_forever

    mcp = create_remote_server(
        base_url, api_key, auth=ServiceUserMiddleware(base_url, api_key)
    )
    app = mcp.http_app(path="/mcp", stateless_http=True)

    async def serve() -> None:
        url = await resolve_tunnel_url(base_url, api_key)
        await serve_forever(app, url, api_key, server_url=base_url)

    asyncio.run(serve())
    return mcp


def run_remote(base_url: str, api_key: str) -> FastMCP:
    """Run the MCP server with the given AYON server URL and API key.

    Args:
        base_url: AYON server URL (e.g. http://localhost:5000)
        api_key: AYON API key.

    Returns:
        FastMCP instance configured with the AYON OpenAPI spec.

    """
    mcp = create_remote_server(base_url, api_key)
    mcp.run(
        transport="streamable-http",
        host="0.0.0.0",  # ruff:ignore[hardcoded-bind-all-interfaces]
        port=int(os.getenv("AYON_MCP_PORT", "8088")),
        show_banner=False
    )
    return mcp


def run_local(base_url: str, api_key: str) -> FastMCP:
    """Run the MCP server with the given AYON server URL and API key.

    Args:
        base_url: AYON server URL (e.g. http://localhost:5000)
        api_key: AYON API key

    Returns:
        FastMCP instance configured with the AYON OpenAPI spec.

    """
    resolved_api_key = api_key or os.getenv("AYON_API_KEY", "")
    mcp = create_mcp_server(base_url, api_key=resolved_api_key)
    mcp.add_middleware(
        StaticApiKeyMiddleware(
            base_url,
            resolved_api_key,
        )
    )
    mcp.add_middleware(TokenMetrics())
    mcp.run(show_banner=False)
    return mcp


if __name__ == "__main__":
    run_local(
        os.getenv("AYON_SERVER_URL", "http://localhost:5000"),
        os.getenv("AYON_API_KEY", "")
    )
