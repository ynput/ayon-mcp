"""Tests for the AYON Actions tools (``list_actions``, ``run_action``)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import httpx2
import pytest
from chuk_tool_processor.guards import SideEffectClass

from ayon_mcp import server as server_module
from ayon_mcp.client import (
    get_global_ayon_public_url,
    set_global_ayon_api_key,
    set_global_ayon_as_user,
    set_global_ayon_client,
    set_global_ayon_delegated_to,
    set_global_ayon_public_url,
)
from ayon_mcp.rest_client import (
    NO_ACTION_TOKEN,
    PUBLIC_URL_ENV,
    RestApiClient,
    server_origin,
    set_global_rest_client,
)
from ayon_mcp.tool_discovery import drop_mutating_tools, tool_side_effect
from ayon_mcp.tools import ALL_TOOLS
from ayon_mcp.tools.actions import list_actions, run_action
from ayon_mcp.tunnel_protocol import SERVER_URL_HEADER, USER_HEADER

BASE_URL = "http://server:5000"
FOLDER_ID = "a" * 32
TASK_ID = "b" * 32
ARCHIVED_ID = "d" * 32


class FakeAyon:
    """REST client whose AYON records requests and answers per path."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.responses: dict[str, httpx2.Response] = {}

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        response = self.responses.get(
            request.url.path, httpx2.Response(200, json={})
        )
        return httpx2.Response(
            response.status_code,
            headers=response.headers,
            content=response.content,
        )

    def answer(self, path: str, body: Any, status: int = 200) -> None:  # ruff: ignore[any-type]
        self.responses[path] = httpx2.Response(status, json=body)

    def client(self) -> RestApiClient:
        client = RestApiClient(BASE_URL)
        client.http_client = httpx2.AsyncClient(
            base_url=BASE_URL,
            timeout=30.0,
            transport=httpx2.MockTransport(self.handle),
        )
        return client

    @property
    def last(self) -> httpx2.Request:
        return self.requests[-1]

    def last_body(self) -> dict[str, Any]:
        return json.loads(self.last.content)


def _fake_api() -> MagicMock:
    fake = MagicMock()
    fake.get_default_settings_variant.return_value = "production"

    def get_folders(
        project_name, folder_ids=None, folder_paths=None, fields=None,
        active=True,
    ):
        folders = [
            {"id": FOLDER_ID, "path": "/film/sh020", "folderType": "Shot",
             "active": True},
            {"id": ARCHIVED_ID, "path": "/film/old", "folderType": "Shot",
             "active": False},
        ]
        return iter([
            folder for folder in folders
            if (active is None or folder["active"] == active)
            and (folder_ids and folder["id"] in folder_ids)
            or (folder_paths and folder["path"] in {
                f"/{path.lstrip('/')}" for path in folder_paths
            })
        ])

    def get_tasks(project_name, task_ids=None, fields=None, active=True):
        tasks = [{"id": TASK_ID, "taskType": "Compositing"}]
        return iter([task for task in tasks if task["id"] in task_ids])

    fake.get_folders.side_effect = get_folders
    fake.get_tasks.side_effect = get_tasks
    return fake


@pytest.fixture
def ayon(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAyon]:
    monkeypatch.delenv(PUBLIC_URL_ENV, raising=False)
    fake = FakeAyon()
    set_global_rest_client(fake.client())
    set_global_ayon_client(_fake_api())
    set_global_ayon_api_key("service-key")
    set_global_ayon_as_user(None)
    set_global_ayon_delegated_to(None)
    set_global_ayon_public_url(None)
    yield fake
    set_global_rest_client(None)
    set_global_ayon_as_user(None)
    set_global_ayon_public_url(None)


# --- list_actions ----------------------------------------------------------


@pytest.mark.asyncio
async def test_list_actions_resolves_folder_path(ayon: FakeAyon) -> None:
    ayon.answer("/api/actions/list", {"actions": [{
        "identifier": "launch-nuke",
        "label": "Nuke",
        "category": "Applications",
        "addonName": "applications",
        "addonVersion": "1.2.0",
        "variant": "production",
        "icon": {"type": "url", "url": "/addons/applications/icon.png"},
    }]})

    result = await list_actions("film", "folder", ["/film/sh020"])

    assert ayon.last.url.path == "/api/actions/list"
    assert ayon.last.url.params["mode"] == "all"
    assert ayon.last.url.params["variant"] == "production"
    assert ayon.last_body() == {
        "projectName": "film",
        "entityType": "folder",
        "entityIds": [FOLDER_ID],
        "entitySubtypes": ["Shot"],
    }
    assert "authorization" not in ayon.last.headers
    dumped = result.model_dump()
    assert dumped["count"] == 1
    assert dumped["actions"][0] == {
        "identifier": "launch-nuke",
        "label": "Nuke",
        "description": None,
        "groupLabel": None,
        "category": "Applications",
        "addonName": "applications",
        "addonVersion": "1.2.0",
        "variant": "production",
    }


@pytest.mark.parametrize("entity", [ARCHIVED_ID, "/film/old"])
@pytest.mark.asyncio
async def test_list_actions_finds_archived_folders(
    ayon: FakeAyon, entity: str
) -> None:
    await list_actions("film", "folder", [entity])

    assert ayon.last_body()["entityIds"] == [ARCHIVED_ID]


@pytest.mark.asyncio
async def test_list_actions_resolves_task_subtypes(ayon: FakeAyon) -> None:
    await list_actions("film", "task", [TASK_ID], variant="staging")

    assert ayon.last.url.params["variant"] == "staging"
    assert ayon.last_body()["entitySubtypes"] == ["Compositing"]


@pytest.mark.asyncio
async def test_list_actions_for_project_needs_no_entities(
    ayon: FakeAyon,
) -> None:
    await list_actions("film", "project")

    assert ayon.last_body() == {"projectName": "film", "entityType": "project"}


@pytest.mark.asyncio
async def test_list_actions_passes_versions_by_id(ayon: FakeAyon) -> None:
    await list_actions("film", "version", ["C" * 32])

    assert ayon.last_body()["entityIds"] == ["c" * 32]
    assert "entitySubtypes" not in ayon.last_body()


@pytest.mark.parametrize(
    ("entity_type", "entities", "error"),
    [
        ("folder", ["/film/missing"], "No folder found"),
        ("task", ["/film/sh020/comp"], "Only folders can be given by path"),
        ("task", None, "entities is required"),
        ("shot", [FOLDER_ID], "Unsupported entity_type"),
    ],
)
@pytest.mark.asyncio
async def test_list_actions_rejects_bad_context(
    ayon: FakeAyon, entity_type: str, entities: list[str] | None, error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        await list_actions("film", entity_type, entities)

    assert ayon.requests == []


# --- run_action ------------------------------------------------------------


async def _run(**overrides: Any) -> Any:  # ruff: ignore[any-type]
    arguments = {
        "project_name": "film",
        "entity_type": "folder",
        "entities": [FOLDER_ID],
        "addon_name": "applications",
        "addon_version": "1.2.0",
        "identifier": "launch-nuke",
        **overrides,
    }
    return (await run_action(**arguments)).model_dump(exclude_none=True)


@pytest.mark.asyncio
async def test_run_action_sends_authorization_and_referer(
    ayon: FakeAyon,
) -> None:
    set_global_ayon_as_user("alice")

    await _run(variant="staging")

    request = ayon.last
    assert request.url.path == "/api/actions/execute"
    assert dict(request.url.params) == {
        "addonName": "applications",
        "addonVersion": "1.2.0",
        "identifier": "launch-nuke",
        "variant": "staging",
    }
    assert request.headers["x-api-key"] == "service-key"
    assert request.headers["x-as-user"] == "alice"
    # The action gets the token: never the service key for another user.
    assert request.headers["authorization"] == NO_ACTION_TOKEN
    assert "service-key" not in request.headers["authorization"]
    assert request.headers["referer"] == BASE_URL


@pytest.mark.asyncio
async def test_run_action_passes_own_key_to_the_action(
    ayon: FakeAyon,
) -> None:
    await _run()

    assert ayon.last.headers["authorization"] == "ApiKey service-key"


@pytest.mark.parametrize(
    ("env", "context", "expected"),
    [
        (None, None, BASE_URL),
        (None, "https://ayon.example.com", "https://ayon.example.com"),
        (
            "https://public.example.com/some/path",
            "https://ayon.example.com",
            "https://public.example.com",
        ),
        (None, "javascript:alert(1)", BASE_URL),
    ],
)
@pytest.mark.asyncio
async def test_referer_precedence(
    ayon: FakeAyon,
    monkeypatch: pytest.MonkeyPatch,
    env: str | None,
    context: str | None,
    expected: str,
) -> None:
    if env is not None:
        monkeypatch.setenv(PUBLIC_URL_ENV, env)
    set_global_ayon_public_url(context)

    await _run()

    assert ayon.last.headers["referer"] == expected


@pytest.mark.asyncio
async def test_run_action_launcher(ayon: FakeAyon) -> None:
    uri = "ayon-launcher://action?server_url=x&token=" + "f" * 64
    ayon.answer("/api/actions/execute", {
        "type": "launcher", "success": True, "payload": {"uri": uri},
    })

    result = await _run()

    assert result["type"] == "launcher"
    assert result["url"] == uri
    assert "their machine" in result["nextStep"]


@pytest.mark.asyncio
async def test_run_action_navigate_becomes_absolute(
    ayon: FakeAyon,
) -> None:
    set_global_ayon_public_url("https://ayon.example.com")
    ayon.answer("/api/actions/execute", {
        "type": "navigate",
        "success": True,
        "payload": {
            "uri": "/projects/film/overview",
            "extra_download": "/api/files/x",
            "extra_clipboard": "copied",
        },
    })

    result = await _run()

    assert result["url"] == "https://ayon.example.com/projects/film/overview"
    assert result["extraDownload"] == "https://ayon.example.com/api/files/x"
    assert result["extraClipboard"] == "copied"


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("/projects/film/overview", "https://ayon.example.com/projects/film/overview"),
        ("projects/film/overview", "https://ayon.example.com/projects/film/overview"),
        ("//downloads.example.com/file", "https://downloads.example.com/file"),
        ("https://other.example.com/x", "https://other.example.com/x"),
    ],
)
@pytest.mark.asyncio
async def test_run_action_resolves_uri_references(
    ayon: FakeAyon, uri: str, expected: str
) -> None:
    set_global_ayon_public_url("https://ayon.example.com")
    ayon.answer("/api/actions/execute", {
        "type": "navigate",
        "payload": {"uri": uri, "extra_download": uri},
    })

    result = await _run()

    assert result["url"] == expected
    assert result["extraDownload"] == expected


@pytest.mark.asyncio
async def test_run_action_redirect_becomes_absolute(ayon: FakeAyon) -> None:
    set_global_ayon_public_url("https://ayon.example.com")
    ayon.answer("/api/actions/execute", {
        "type": "redirect",
        "payload": {"uri": "/projects/film/overview", "new_tab": True},
    })

    result = await _run()

    assert result["url"] == "https://ayon.example.com/projects/film/overview"


@pytest.mark.asyncio
async def test_run_action_simple_and_query(ayon: FakeAyon) -> None:
    ayon.answer("/api/actions/execute", {
        "type": "simple", "success": False, "message": "No template",
    })
    simple = await _run()
    assert simple["success"] is False
    assert simple["message"] == "No template"
    assert "nextStep" not in simple

    ayon.answer("/api/actions/execute", {
        "type": "query", "success": True, "payload": {"query": {"tab": 2}},
    })
    query = await _run()
    assert query["query"] == {"tab": 2}
    assert "web UI" in query["nextStep"]


@pytest.mark.asyncio
async def test_run_action_form_round_trip(ayon: FakeAyon) -> None:
    ayon.answer("/api/actions/execute", {
        "type": "form",
        "success": True,
        "payload": {
            "title": "Create folders",
            "submit_label": "Create",
            "fields": [
                {"type": "text", "name": "prefix", "value": "sh"},
                {"type": "hidden", "name": "token", "value": "t"},
            ],
        },
    })

    form = await _run()

    assert form["form"]["title"] == "Create folders"
    assert form["form"]["fields"][0] == {
        "type": "text", "name": "prefix", "value": "sh", "supported": True,
    }
    assert "form_data" in form["nextStep"]
    assert "formData" not in ayon.last_body()

    await _run(form_data={"prefix": "sq", "token": "t"})

    assert ayon.last_body()["formData"] == {"prefix": "sq", "token": "t"}
    assert ayon.last_body()["entityIds"] == [FOLDER_ID]


@pytest.mark.asyncio
async def test_run_action_form_with_file_field(ayon: FakeAyon) -> None:
    ayon.answer("/api/actions/execute", {
        "type": "form",
        "payload": {"title": "Import", "fields": [
            {"type": "file", "name": "csv"},
        ]},
    })

    result = await _run()

    assert result["form"]["fields"][0]["supported"] is False
    assert "web UI" in result["nextStep"]


@pytest.mark.asyncio
async def test_run_action_reports_ayon_error(ayon: FakeAyon) -> None:
    ayon.answer(
        "/api/actions/execute",
        {"detail": "You are not allowed to run this action"},
        status=403,
    )

    with pytest.raises(ValueError, match="403: You are not allowed"):
        await _run()


# --- REST client -----------------------------------------------------------


@pytest.mark.asyncio
async def test_forward_adds_action_headers_only_for_execute(
    ayon: FakeAyon,
) -> None:
    client = ayon.client()
    for path in ("/api/actions/execute", "/api/actions/list"):
        request = httpx2.Request("POST", BASE_URL + path, json={})
        response = await client.forward(request)
        await response.aclose()

    execute, listing = ayon.requests
    assert execute.headers["authorization"] == "ApiKey service-key"
    assert execute.headers["referer"] == BASE_URL
    assert "authorization" not in listing.headers
    assert "referer" not in listing.headers


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://ayon.example.com/", "https://ayon.example.com"),
        ("http://server:5000/api", "http://server:5000"),
        ("ftp://ayon", None),
        ("", None),
        (None, None),
    ],
)
def test_server_origin(url: str | None, expected: str | None) -> None:
    assert server_origin(url) == expected


# --- Classification and registration --------------------------------------


def test_classification() -> None:
    assert list_actions in ALL_TOOLS
    assert run_action in ALL_TOOLS
    assert tool_side_effect(list_actions) is SideEffectClass.READ_ONLY
    assert tool_side_effect(run_action) is SideEffectClass.WRITE
    assert drop_mutating_tools([list_actions, run_action]) == [list_actions]


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({USER_HEADER: "alice"}, None),
        (
            {USER_HEADER: "alice", SERVER_URL_HEADER: "https://ayon.example"},
            "https://ayon.example",
        ),
    ],
)
@pytest.mark.asyncio
async def test_service_user_middleware_sets_public_url(
    monkeypatch: pytest.MonkeyPatch,
    headers: dict[str, str],
    expected: str | None,
) -> None:
    monkeypatch.setattr(server_module, "get_http_headers", lambda **_: headers)
    monkeypatch.setattr(
        server_module, "get_ayon_api", lambda *_: MagicMock()
    )
    middleware = server_module.ServiceUserMiddleware(
        "http://ayon", "service-key"
    )
    seen: dict[str, str | None] = {}

    async def call_next(context):
        seen["public_url"] = get_global_ayon_public_url()

    await middleware.on_call_tool(MagicMock(), call_next)

    assert seen == {"public_url": expected}
