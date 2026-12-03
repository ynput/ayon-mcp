"""Settings for the addon."""
from typing import Any

from ayon_server.config.serverconfig import get_server_config
from ayon_server.settings import BaseSettingsModel, SettingsField

DEFAULT_VALUES: dict[str, Any] = {}
ENDPOINT_PATH = "/api/mcp"


async def get_endpoint_url() -> str:
    """Return the MCP endpoint URL, or only its path if the URL is unknown.

    The server URL comes from the Global settings ("Server URL", AYON
    1.17.3 or newer), cached in Redis. It is not built from request
    headers, which the client controls.

    Returns:
        The endpoint URL, e.g. https://ayon.example.com/api/mcp.

    """
    config = await get_server_config()
    server_url = getattr(config, "server_url", "")  # AYON < 1.17.3
    return f"{server_url.rstrip('/')}{ENDPOINT_PATH}"


class MCPSettings(BaseSettingsModel):
    """Connect Claude, ChatGPT and other AI apps to AYON.

    The **MCP endpoint** below is the address AI apps connect to. If it
    shows only `/api/mcp`, set the Server URL in Studio settings → Server.

    Each user connects with their own key: **Account → Profile → Personal
    API keys → Create key**. AYON then shows the setup to copy for Claude
    Code, VS Code and Claude Desktop.
    """

    # Read-only: AYON lists an addon in the settings only when its model
    # has a field, and this one shows where clients connect. The addon's
    # default settings fill in the server URL (see get_endpoint_url).
    endpoint_url: str = SettingsField(
        default=ENDPOINT_PATH,
        title="MCP endpoint",
        widget="label",
        scope=["studio"],
    )
