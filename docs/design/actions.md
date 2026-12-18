# AYON Actions tools

Tracks [ynput/ayon-mcp#41](https://github.com/ynput/ayon-mcp/issues/41).

Addons expose operations on a project or entity as AYON Actions: launch a
DCC, create the folder structure, apply a template, run a server-side
script. The web UI shows them in its action menu. The MCP should let an
assistant answer "what can I run on `/film/sh020`?" and then run one,
filling in the action's form when it has one.

## Why the raw REST tools are not enough

The OpenAPI mode exposes `POST /api/actions/list` and
`POST /api/actions/execute`, but:

- **Execute always fails with 403.** `execute_action` in the backend
  (`api/actions/actions.py`) requires an `Authorization` header and passes
  its second word to the action executor as `access_token`. The MCP sends
  only `x-api-key`. Authentication itself still prefers `x-api-key`
  (`ayon_server/api/auth.py: user_from_request`), so sending both headers
  works and `x-as-user` / `x-as-application` still apply.
- **Launcher URIs point at localhost.** The backend builds the
  `ayon-launcher://action?server_url=…` URI from the `Referer` header
  (scheme and host only) and falls back to `http://localhost:5000`.
- The agent has to build an `ActionContext` (entity type, ids, subtypes)
  and has to know to list with `mode=all` to get dynamic actions too
  (the endpoint defaults to `simple`).
- A `form` response needs a second execute call with the same context plus
  `formData`; nothing tells the agent so.

`ayon-python-api` already has `get_actions` / `trigger_action`, but its
`get_headers` sends only `X-Api-Key` for API keys, so it hits the same 403.

## Tools

Both live in `services/mcp/ayon_mcp/tools/actions.py` and call AYON through
the shared `RestApiClient`, which already handles `x-as-user` and
`x-as-application`.

### `list_actions` (read-only)

```
list_actions(project_name, entity_type, entities=None, variant=None)
```

- `entity_type`: one of `project`, `folder`, `task`, `product`, `version`,
  `representation`, `workfile`, `list` (the backend's `ActionEntityType`).
- `entities`: entity ids, or for folders also folder paths
  (`/film/sh020`). Not used for `project`.
- Ids and subtypes are resolved through GraphQL: `folderType` for folders,
  `taskType` for tasks, `productType` for products. Other entity types are
  sent without subtypes.
- Calls `POST /api/actions/list?mode=all`.
- Returns per action: identifier, label, description (when present),
  category, addonName, addonVersion, variant, and the resolved context so
  the agent can pass the same entities to `run_action`.

### `run_action` (write, needs `confirm_mutation`)

```
run_action(project_name, entity_type, entities, addon_name, addon_version,
           identifier, variant=None, form_data=None)
```

An action can do anything, so it is classified as a write: it goes through
the guard chain and `confirm_mutation`, and read-only mode
(`AYON_MCP_READ_ONLY`) drops it. It is not classified as destructive: most
actions are not, and `strict` mode would otherwise block every action. The
server already enforces access-group action whitelists.

Sends `Authorization` and `Referer: <public server URL>` besides the usual
headers. AYON hands the `Authorization` token to the action
(`executor.access_token`), so it is `ApiKey <key>` only when the key is the
caller's own (stdio and remote http mode). In tunnel mode the key belongs to
the service user, and an action calling AYON with it would act as the
service user, without the limits of an application; there the header
carries a value that authenticates nobody. An action that calls AYON with
that token fails rather than escalating. No addon in the AYON repos reads
`access_token` today. Returns a typed result per response type:

| type | returned to the agent |
| --- | --- |
| `form` | title, fields (name, type, label, value, options, required, min/max, …) and a hint to call again with the same context plus `form_data` |
| `simple` | success and message |
| `navigate` | absolute URL: public server URL + the relative `uri` |
| `redirect` | the `uri` as is |
| `launcher` | the `ayon-launcher://` URI, for the user to open on their machine: the launcher runs next to the user, not next to the MCP |
| `query` | the message; a note that it only applies in the web UI |

`extra_clipboard` and `extra_download` are passed through for every type.

## Public server URL

The `Referer` must be an address the user's machine can reach, which is
often not `AYON_SERVER_URL` (an ASH service typically talks to
`http://server:5000`). Precedence:

1. `AYON_MCP_PUBLIC_URL`, when set.
2. In tunnel mode, the URL the MCP client called on the AYON server. The
   addon sends it in `x-ayon-mcp-server-url` next to `x-ayon-mcp-user`,
   and drops client-sent copies. An older addon does not send it; the
   header is optional, so the tunnel protocol version does not change.
3. `AYON_SERVER_URL`.

## Decisions on the open questions

- **`file` form fields**: not supported in v1. They are returned marked
  `supported: false`, and the result says the action needs the web UI.
  Base64 uploads through an LLM are a poor fit.
- **Per-user action config** (`/api/actions/config`, `configFields`): left
  out of v1.
- **Field `rules` and `enum_resolver`**: passed through as they are. The
  web UI evaluates them on the client; the MCP does not.

## Raw REST tool

The OpenAPI `POST /api/actions/execute` tool gets the same two headers, so
it stops failing with 403. It is already classified as a write by
`rest_policy` (POST default).

## Tests

- `tests/fake_ayon_server.py`: `/api/actions/list` and
  `/api/actions/execute`; execute answers 403 without `Authorization`
  and echoes the `Referer` into its launcher URI.
- Unit tests: id/path/subtype resolution, every response type mapping
  (navigate becomes absolute), the form round trip, `run_action` refused
  without `confirm_mutation` and dropped in read-only mode, the public URL
  precedence, the tunnel header (sent by the addon, client copies dropped).
- Integration (`integration` mark): list actions on a real folder.

## Risks

- Dynamic listing runs addon code and can be slow; the list call gets a
  longer timeout than the client default of 30 s.
- `client_type` exists in `ActionContext` on newer servers only; it is not
  sent.
- The tunnel header is set by the addon (server side). Until the addon is
  updated, tunnel mode falls back to `AYON_MCP_PUBLIC_URL` /
  `AYON_SERVER_URL`.
