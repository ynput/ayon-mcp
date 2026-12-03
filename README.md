# AYON MCP Server

MCP ([Model Context Protocol](https://modelcontextprotocol.io)) server for
the [AYON](https://ynput.io/ayon/) pipeline platform. It lets AI assistants
like Claude browse and operate an AYON server: projects, folder hierarchies,
tasks, publishes, the event stream, and addon settings.

> [!WARNING]
> Not recommended for production use. An LLM-driven assistant can call the
> wrong tool, or call the right tool with wrong arguments, and write tools
> go through AYON's operations endpoint with real permissions — mistakes can
> mutate or delete production data. Use a restricted API key, review
> mutations before confirming, and prefer a non-production server until
> you've validated the behavior for your workflow. A [guard chain](#guardrails)
> adds defense in depth, but is not a substitute for these precautions.

## Requirements

- Python 3.10+ (or [uv](https://docs.astral.sh/uv/), which handles Python for you)
- A reachable AYON server and an API key
  (see [Getting your API key](#getting-your-api-key), or a service user key)

## Usage

## Remote MCP server as AYON service
You can quickly setup MCP server for remote connections by using it as AYON service:

1) Install ayon-mcp as an AYON addon (build it if necessary: `python -X dev ./create_package.py`)
2) Set up the service - in AYON, go to Services (`V+V`) > New Service, select your host, pick the *AYON MCP Server* addon, and select the version.

Once done, service will start and you can add MCP server as remote server. See examples below.

> [!NOTE]
> When running MCP as an AYON service, you can use `https://<server_name>/api/mcp` as your stable URL in
> client configuration. When running as standalone server (using containers or directly), you need accessible
> host ip address and port exposed. For manual setup using tunnel mode, see Technical details below.

<details>
<summary>
Technical details - tunnel mode
</summary>
### Through the AYON server (tunnel mode)

The MCP addon serves the MCP endpoint on the AYON server, and the service answers it
through a WebSocket tunnel. A service run by ASH (the AYON Services page) uses tunnel mode
by default; elsewhere set `AYON_MCP_TRANSPORT=tunnel` or run `ayon-mcp --tunnel`. To keep
an ASH service listening on a port instead, set `AYON_MCP_TRANSPORT=http` on it. The
service then opens no port: it
connects out to the addon's WebSocket (`/api/addons/mcp/<version>/ws`), and MCP clients
use the AYON server itself:

```
https://<ayon-server>/api/mcp
```

`/api/mcp` redirects (307) to the MCP addon of the production bundle,
`/api/addons/mcp/<version>/mcp`, so client configuration survives addon updates. It needs
an AYON server with that redirect; on older servers use the versioned URL directly.

The addon forwards plain HTTP through the tunnel and streams responses back
chunk by chunk, so SSE responses (progress notifications) are not buffered.

- Clients authenticate against AYON as usual (`x-api-key` or `Authorization` header).
  Unauthenticated requests never reach the service, and neither do the caller's credentials:
  the addon passes only the authenticated user name. The service calls AYON with its own
  `AYON_API_KEY` and `x-as-user: <user>`, so the caller's permissions apply.
- `AYON_API_KEY` must belong to a service user. Only service users can open the tunnel.
- Tunnel URL: `AYON_MCP_TUNNEL_URL` if set; otherwise the addon given by
  `AYON_ADDON_NAME`/`AYON_ADDON_VERSION` (ASH sets these for services it runs); otherwise
  the MCP addon of the production bundle, looked up when the service starts.
- Each addon version has its own endpoint and tunnels, so production and staging services
  don't mix.
- The MCP app runs stateless, so several service replicas can connect at once.
  The addon prefers a tunnel held by the worker serving the request and otherwise routes
  through Redis to the worker holding one, so any number of server workers and replicas work.
- Responses are flow controlled per request: a client that reads slowly holds back only its
  own response, and server memory per request stays bounded (about 1 MiB).
- If the service can't open the tunnel it logs why once and keeps retrying every ~30 s:
  wrong or non-service `AYON_API_KEY`, a tunnel protocol version mismatch between service
  and addon (run the service of the addon's version), or no MCP addon of that version on
  the server (or use `AYON_MCP_TRANSPORT=http`).
</details>


### Connecting without an API key

When the AYON server has an authorization server (OAuth), an MCP client that
supports it needs only the address:

```sh
claude mcp add --transport http ayon https://<ayon-server>/api/mcp
```

The first connection opens AYON in your browser: log in if asked, check
which app is asking and approve it. The client then acts with your
permissions, through the MCP endpoint only, until you disconnect it in AYON.
Like any app, it can't manage accounts, credentials or the server, and
doesn't see secret user data. An administrator acting as another user
can't use MCP.

This works in tunnel mode, where the client talks to the AYON server and
the server checks the approval. A service listening on its own port takes
an API key. So does a server without an authorization server: it answers
the address with a plain 401.

### Getting your API key

Without an authorization server, every MCP client needs an AYON API key. Use a personal key of your own
AYON user, so the MCP acts with your permissions. Create it through AYON's
API (AYON 1.17.3 or newer; older versions fail on a user's first key).
Replace the server address, your user name and your password:

```sh
AYON=https://ayon.example.com
TOKEN=$(curl -s -X POST "$AYON/api/auth/login" -H 'content-type: application/json' \
  -d '{"name": "<you>", "password": "<password>"}' | jq -r .token)
KEY=$(openssl rand -hex 16)
curl -X POST "$AYON/api/users/<you>/apikeys" \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d "{\"label\": \"mcp-laptop\", \"key\": \"$KEY\", \"expires\": $(( $(date +%s) + 90 * 86400 ))}"
echo "$KEY"
```

The key expires after 90 days. It is shown only by the last command, and
AYON stores only its hash. Use it in one of the remote (http)
configurations below, with `$AYON/api/mcp` as the URL. To revoke it,
`DELETE $AYON/api/users/<you>/apikeys/<id>` (the id is listed by
`GET $AYON/api/users/<you>/apikeys`).

## VSCode (and derivates)
You can manually configure MCP servers by editing the `mcp.json` file. There are two locations for this file:

**Workspace:** create or open `.vscode/mcp.json` in your project. Include this file in source control to share MCP server configurations with your team.
**User profile:** run the MCP: Open User Configuration command to open the `mcp.json` file in your user profile folder. Servers configured here are available across all your workspaces. When you use multiple profiles, each profile can have its own MCP server configuration.
You can also run MCP: Add Server in the Command Palette (`Ctrl+Shift+P`) to add a server through a guided flow, choosing either Workspace or Global as the target.

### Local (stdio)

Add following:
```json
{
  "servers": {
    "ayon-mcp": {
      "type": "stdio",
				"command": "pwsh",
				"args": [
				"-NoLogo", "-NonInteractive", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
        "/path/to/ayon-mcp/scripts/start_local.ps1",
				"--api-key", "${api_key}",
        "--host", "http://localhost:5000"
      ],
      "env": {
      }
    }
  }
}
```
On Linux and macOS, use `bash` with `scripts/start_local.sh` instead.

### Remote (http)

For remote server (replace `server_name` - it can be localhost in case you are running it locally in a container).
See above for differences between running it as AYON service, standalone server or local mode.
```json
{
	"servers": {
		"ayon-mcp-remote": {
			"url": "https://<server_name>/api/mcp",
			"headers": {
				"x-api-key": "<your-api-key-or-env-var>"
			},
			"type": "http"
		}
	},
	"inputs": []
}
```

On Linux and macOS, use `bash` with `scripts/start_local.sh` instead.

### Claude Code

#### Local (stdio)

```sh
claude mcp add ayon-mcp \
  -e AYON_SERVER_URL=http://localhost:5000 \
  -e AYON_API_KEY=your-api-key \
  -- pwsh "path/to/ayon-mcp-repo/scripts/start_local.ps1"
```


### Remote (http)

See above for differences between running it as AYON service, standalone server or local mode. 

```sh
claude mcp add --transport http ayon-mcp-remote \
  https://<server_name>/api/mcp \
  --header "x-api-key: your-api-key"
```

### Claude Desktop

Claude Desktop only supports local (stdio) MCP servers configured through its
`claude_desktop_config.json` — see
[this guide](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)
for the file's location on your platform. Add:

```json
{
  "mcpServers": {
    "ayon-mcp": {
      "command": "pwsh",
      "args": [
        "-NoLogo", "-NonInteractive", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
        "/path/to/ayon-mcp/scripts/start_local.ps1",
        "--api-key", "your-api-key",
        "--host", "http://localhost:5000"
      ]
    }
  }
}
```

On Linux and macOS, use `bash` with `scripts/start_local.sh` instead.

### Streamable HTTP

You can run docker container as a AYON service or locally.
The MCP endpoint is then served at `http://<host>:8088/mcp`.
The port can be changed using environment variable `AYON_MCP_PORT`


## Advanced Configuration

Environment variables (or the matching CLI flags):

| Variable | Meaning |
| --- | --- |
| `AYON_SERVER_URL` | e.g. `https://ayon.mystudio.com` or `http://localhost:5000` |
| `AYON_API_KEY` | API key of the user the assistant acts as |
| `AYON_MCP_TOOL_EXPOSURE` | Set direct-tool surface (tools are directly exposed) |
| `AYON_MCP_ENABLE_OPENAPI_TOOLS` | set to `false` to disable all OpenAPI REST tools |
| `AYON_MCP_PORT` | control port the MCP service will listen on |
| `AYON_MCP_TRANSPORT` | `http` or `tunnel` for remote mode (default: `tunnel` under ASH, otherwise `http`) |

Telemetry:
| Variable | Meaning |
| --- | --- |
| `AYON_MCP_OTEL_ENABLED` | Set to `true` to enable OpenTelemetry (default: `false`) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | OTLP endpoint for metrics/logs |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | OTLP endpoint for traces  |

The assistant inherits the permissions of that user — use a restricted
user if you only want read access.

For the Docker service, set `AYON_MCP_OTEL_ENABLED=true` to export traces,
metrics, and logs to the configured OTLP endpoints. OpenTelemetry is disabled
by default.


## Tools

By default, the server exposes five discovery tools instead of every AYON
operation schema. Use `search_ayon_tools` to find a capability,
`get_ayon_tool_schema` to inspect its arguments, and `call_ayon_tool` to run
it. This keeps the initial MCP tool schema payload small even when OpenAPI
generation produces many endpoints. State-changing tools require
`confirm_mutation=true` only after the user explicitly authorizes the change.

Set `AYON_MCP_TOOL_EXPOSURE=direct` to restore the legacy direct-tool surface
for compatibility.

| Area | Tools |
| --- | --- |
| Projects | `list_projects`, `get_project`, `get_server_info` |
| Entities (read) | `get_folder_hierarchy`, `list_folders`, `list_tasks`, `list_products`, `list_versions`, `list_representations`, `get_entity`, `query_graphql` |
| Entities (write) | `create_entity`, `update_entity`, `delete_entity`, `add_comment` |
| Events | `list_events`, `get_event`, `dispatch_event` |
| Settings | `list_addons`, `list_bundles`, `get_addon_settings`, `set_addon_settings` |

Write tools modify production data through the standard AYON operations
endpoint, so server-side validation, permissions and events all apply.

### Guardrails

Every call routed through the discovery surface also passes through a
[chuk-tool-processor](https://pypi.org/project/chuk-tool-processor/) guard
chain (schema validation, side-effect gating, sensitive-data
and output-size checks) before it reaches AYON. See
[`docs/design/guardrails.md`](docs/design/guardrails.md) for the design.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AYON_MCP_GUARDS` | `default` | `default` - the standard chain. `strict` - also blocks destructive tools (e.g. `delete_entity`) regardless of `confirm_mutation`, and blocks an identical tool call after it failed 3 times. `off` (or `false`/`0`/`no`) - disables the guard chain entirely. |
| `AYON_MCP_READ_ONLY` | `false` | When truthy, write/destructive tools are not registered at all (in both discovery and direct exposure mode) and are refused if called. Enforced even with `AYON_MCP_GUARDS=off`. |
| `AYON_MCP_ADMIN_TOOLS` | `false` | When truthy, registers REST tools for admin/security endpoints (secrets, API keys, auth/sessions, user and access management, `/api/system/*`, services, addon/installer uploads). Hidden by default, reads included. |
| `AYON_MCP_POLICY_SETTINGS` | `true` | Read the per-user policy from the MCP addon's settings (see below). `false` gives every caller the env var policy. |

#### Per-user policy

The three variables above set the service-wide ceiling: the most permissive
policy any caller can get. The MCP addon's studio settings (*AYON MCP server*)
can narrow it per caller:

- **Rules** match callers by user name, user level (admin, manager, user,
  guest, service) or default access group. Each rule sets guards,
  read-only and admin tools to *Inherit* or a value, and can filter
  tools:
  - *Curated and addon tools*: an allowlist or denylist of patterns.
  - *REST tools*: turn them off, cap their side effect (e.g. only REST
    reads while curated write tools stay), and an allowlist or denylist.

  A pattern matches a tool's name (`set_*`), namespace
  (`ayon.addon.shotgrid`), qualified name (`ayon.entities.*`) or, for REST
  tools, its endpoint (`GET /api/projects/*`). Patterns are
  case-sensitive globs; prefix one with `re:` for a regex matched against
  the whole value (`re:^(get|list)_.*`). An allowlist without patterns
  allows no tool.
- Every enabled rule matching the caller applies, the strictest value
  of each setting wins, and a tool must pass every matching rule's
  filter. A rule can turn read-only on but not off, hide
  admin tools but not show them when the service hides them, and set
  guards stricter but not looser than `AYON_MCP_GUARDS`.
- The **default policy** applies to callers no rule matches.
- Empty settings leave the env vars in charge. To show admin tools to some
  users only, run the service with `AYON_MCP_ADMIN_TOOLS=true` and turn
  them off in the default policy and the other users' rules.

Callers only see the tools their policy allows; calling a write tool in
read-only mode is refused with the reason. `get_server_info` reports the
caller's policy (`mcpPolicy`), and
`ayon-mcp --explain-policy <user>` prints any user's policy and visible
tools (needs an admin or service API key). The service reads the settings
with its own API key, from the MCP addon of the bundle of
`AYON_MCP_ADDON_VARIANT` (default `production`), and caches them and each
caller's user record for *Policy refresh* seconds. Per-user policy needs
the default `discovery` exposure mode; `direct` mode keeps the env var
policy for everyone.

Generated REST tools are classified by HTTP method (`GET` read-only,
`POST`/`PUT`/`PATCH` write, `DELETE` destructive), with a reviewed override
table for endpoints where the method doesn't match the effect (e.g.
`POST /api/query` is read-only, `POST /api/system/restart` is destructive).
Both the overrides and the admin endpoint patterns live in
[`services/mcp/ayon_mcp/rest_policy.py`](services/mcp/ayon_mcp/rest_policy.py).
When the AYON server adds endpoints,
`services/mcp/scripts/suggest_rest_policy.py` can ask a local Ollama model
for classification suggestions to review - its output is never used at
runtime.

### OpenAPI REST Tools

Besides the curated tools, every operation of the AYON REST API is available
as a tool. They need AYON server 1.17.0 or newer, which `package.py` enforces
when a bundle is validated. When the server is started from the command line,
an older AYON server is only reported as a warning. Use `ayon-mcp` 0.2.0 with
older servers.

The tools are built at startup with FastMCP's `from_openapi`, and run behind
the same discovery provider, policy and guards as the curated tools:

- Tool names are the API's operation ids. If a curated tool already has that
  name, the REST tool gets the `openapi_` prefix, e.g. `openapi_get_project`.
- Inputs use the spec's real types. Request body fields are top-level
  arguments of the tool, next to the path and query parameters.

REST tools are **enabled by default** and are available through the discovery
tools. They are registered directly only when `AYON_MCP_TOOL_EXPOSURE=direct`
is set.

On startup, AYON MCP:

1. Fetches `<AYON_SERVER_URL>/openapi.json` and builds the tools from it. The
   tools are only rebuilt on the next start, so restart the service after an
   AYON server upgrade.
2. If that fails (AYON unreachable, invalid spec), logs a warning and uses the
   tracked `services/mcp/ayon_openapi.json` instead. Its endpoints may differ
   from those of your server, so some calls can return `404`.
3. If that fails too, it logs an error and starts with the curated tools only.

Only credentials from the caller's context, and headers the operation declares
and the call sets, are sent to AYON. Other HTTP headers of the MCP client are
dropped.

To disable REST tools, set:

- `AYON_MCP_ENABLE_OPENAPI_TOOLS=false`

Accepted falsey values are: `0`, `false`, `no`, `off` (case-insensitive).

To refresh the tracked spec, then review the changed endpoints against
`services/mcp/ayon_mcp/rest_policy.py`:

```sh
cd services/mcp
uv run python -m scripts.update_openapi_spec --server-url <url> --api-key <key>
```

### Addon MCP Tools

Addons can ship their own MCP tools without any change in this repository.
Right after the server starts (in the background, so a slow AYON does not
delay it), AYON MCP:

1. Fetches `GET /api/addons` to list installed addons
2. For each addon active in the configured variant, requests
   `GET /api/addons/{name}/{version}/mcp/tools`
3. Skips addons that answer 404 or a JSON response without `tools`
4. Registers every returned tool as `{namespace}_{name}` in the discovery
   catalog (`search_ayon_tools`, `get_ayon_tool_schema`, `call_ayon_tool`)

The addon endpoint returns:

```json
{
  "namespace": "reports",
  "tools": [
    {
      "name": "list_metrics",
      "description": "List available metrics from the Reports catalog.",
      "parameters": {
        "type": "object",
        "properties": {"project_name": {"type": "string"}},
        "required": ["project_name"]
      },
      "endpoint": {
        "method": "GET",
        "path": "/api/addons/reports/{version}/metrics"
      }
    }
  ]
}
```

- `{version}` in `endpoint.path` is replaced with the addon version.
- `{param}` placeholders matching an argument name become path parameters.
- Remaining arguments are sent as query parameters for `GET` (arguments
  set to `null` are left out) and as a JSON body for other methods.
- The manifest is the addon's own side-effect policy: `sideEffect`
  (`read_only`, `write` or `destructive`) classifies a tool, `readOnly:
  true` is a shorthand for `read_only` (use it for `POST` query
  endpoints). Without either, the HTTP method decides as for OpenAPI
  REST tools: `GET` is read-only, `POST`/`PUT`/`PATCH` write and `DELETE`
  destructive. Write and destructive tools require
  `confirm_mutation=true`, go through the same guard chain as curated
  tools (`AYON_MCP_GUARDS`) and are not exposed in `AYON_MCP_READ_ONLY`
  mode.
- Manifests are capped: at most 50 tools per addon, descriptions are cut
  at 2000 characters and a tool whose `parameters` schema exceeds 20 kB is
  skipped. Responses are capped by the guard chain's output size limit.
- `endpoint.path` must start with `/api/addons/{name}/{version}/` and
  contain no `..` segments; tools pointing elsewhere are skipped with a
  warning. The resolved path is checked again before every call.
- Only addon versions active in the configured variant are queried:
  `AYON_MCP_ADDON_VARIANT`, else `AYON_DEFAULT_SETTINGS_VARIANT`, else
  `production`. `production`/`staging` use the matching bundle; any other
  value is treated as a dev bundle name. Addons outside that bundle are
  skipped.
- Addons are queried concurrently, each with its own timeout, so one slow
  addon only loses its own tools.
- Calls run with the caller's identity, and the addon applies its own ACL
  to it: the caller's `x-api-key` in remote mode, the service key with
  `x-as-user` in tunnel mode, and the configured `AYON_API_KEY` in local
  mode (a service or admin key there means addon tools run with admin
  rights).
- The HTTP method is a minimum: `PUT` and `PATCH` tools can never be
  declared read-only and `DELETE` tools are always destructive (a lower
  manifest value is ignored with a warning), so they always need
  `confirm_mutation` and are hidden in read-only mode. Only `POST` may be
  declared lower than its default.
- An addon whose `/mcp/tools` request fails (5xx, timeout, network, a
  response that is not JSON) is retried on every refresh; an addon
  answering 404 is not.
- Tool names must be unique. When two addons declare the same
  `{namespace}_{name}` (only possible with a custom `namespace`), the
  addon listed first by `GET /api/addons` keeps it, and the warning names
  both addons. A built-in tool always wins over an addon tool.

Known limitations:

- Addon tools are only exposed in discovery mode; in direct mode
  discovery is skipped entirely.
- `confirm_mutation` is reserved by `call_ayon_tool`; an addon tool that
  declares a parameter with that name is skipped with a warning.
- Discovery runs with the configured `AYON_API_KEY`, never as the calling
  user. That key needs read access to `/api/addons` and to each addon's
  `/mcp/tools` endpoint, otherwise the affected addon is skipped (logged
  as a warning). A dev bundle variant also calls `GET /api/bundles`, so the
  key needs that access too; without it only a "Bundle not found" warning
  appears and no addon tools are discovered.

Bundle changes: every replica checks which addon versions the variant
uses at most every `AYON_MCP_ADDON_REFRESH_SECONDS` (default 60, `0`
turns the periodic check off), on the next discovery call, and re-reads
the manifests only when a version changed. The check runs in the
background, so the call that triggered it is answered with the current
tools. A tool name the replica does not know (not an alias of a known
tool, nor an addon tool hidden in read-only mode) triggers an immediate
check that the call waits for (at most every 10 seconds), so a tool
listed by an already updated replica resolves on the others too.

To disable discovery, set:

- `AYON_MCP_ENABLE_ADDON_TOOLS=false`

## Development and tests

MCP clients use ``/api/addons/mcp/{version}/mcp`` (or the server's
``/api/mcp``, which redirects to the production version).
        """
Each addon version has its own hub and Redis keys, so production
and staging services each serve their own version's endpoint.


### Running tests
Test dependencies (pytest, pytest-ayon, dotenv, ...) live in the `test`
dependency group and are not installed by a plain `uv sync`. Install them
with:

```sh
uv sync --group test
```

To run integration tests (requiring connection to the server), either set
`AYON_SERVER_URL` and `AYON_API_KEY` or create `.env` file in `./tests`.
Once set, the integration tests will run. There is also pytest mark *integration*.

```sh
uv run pytest
```

### LLM agent tests

`tests/test_llm_agent.py` drives the MCP server through a real local model
(via [Ollama](https://ollama.com)) to check that it can discover and call
AYON tools correctly. These are marked `llm` and **disabled by default**
(`addopts` deselects `-m "not llm"`) since they need Ollama running with a
tool-calling model pulled.

Setup:

```sh
# installs Ollama if missing, starts it, and pulls the default model (qwen2.5:7b)
./scripts/setup_ollama.ps1   # or scripts/setup_ollama.sh on Linux/macOS
```

Run just the LLM tests:

```sh
uv run pytest -m llm tests/test_llm_agent.py
```

Configure via environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama API base URL |
| `OLLAMA_MODEL` | `qwen2.5:7b` | Model tag to drive the agent with |

If Ollama isn't reachable or the model isn't pulled, the tests skip
themselves rather than fail. Each scenario's outcome (checks, tool calls,
token/latency metrics) is written to `tests/reports/`.

#### Claude instead of a local model

`tests/test_llm_agent_claude.py` runs the same scenarios against the real
Anthropic API instead of Ollama - useful to compare a small local model
against Claude, at the cost of real API credits per run. Also marked `llm`
and disabled by default.

```sh
ANTHROPIC_API_KEY=sk-ant-... uv run pytest -m llm tests/test_llm_agent_claude.py
```

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | — | Required; tests skip themselves if unset |
| `ANTHROPIC_MODEL` | `claude-opus-5` | Model id to drive the agent with |

The `OTEL_EXPORTER_OTLP_ENDPOINT`/`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`
telemetry options below apply here too.

#### Optional: telemetry

When an OTLP collector is reachable at `OTEL_EXPORTER_OTLP_ENDPOINT`, the
spawned MCP server is launched through `opentelemetry-instrument` so its
real traces/metrics show up there too (mirrors the split the Dockerfile
uses: metrics/logs go through Vector's OTLP source, traces go straight to
Tempo's OTLP receiver, since Vector can't round-trip OTLP trace framing):

```sh
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 \
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://localhost:4319 \
uv run pytest -m llm tests/test_llm_agent.py
```

Point these at wherever your Vector/Tempo (or other OTLP-compatible)
collector's endpoints are published on the host.

For example telemetry stack, see ayon-vector repo.


### Benchmarking the LLM agent

Run the LLM scenarios repeatedly and aggregate their efficiency metrics:

```sh
uv run python scripts/benchmark_llm_agent.py --runs 5
```

The benchmark continues after a failing pytest run. It writes each raw report
and an aggregate summary to `tests/reports/benchmarks/`. The aggregate reports
average pass rate, turns, prompt tokens, completion tokens, and wall time per
scenario. Prompt tokens are cumulative across all model turns in a scenario,
so a run that needs more tool-calling turns will cost more.

## Notes
With local / stdio mode, the output can be cluttered by messages coming from your shell profile
init - you might want to mitigate that to reduce amount of warnings from your agent console. For
example how to do it with powershell, follow the example of adding MCP server to VSCode.
