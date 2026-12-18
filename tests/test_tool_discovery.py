"""Tests for the compact chuk-backed AYON tool discovery surface."""

from __future__ import annotations

import copy
import threading

import pytest

from ayon_mcp.client import get_global_ayon_as_user, set_global_ayon_as_user
from ayon_mcp.tool_discovery import AyonDynamicToolProvider, create_curated_tools


def get_project(project_name: str) -> dict[str, str]:
    """Get a project by name."""
    return {"name": project_name}


def delete_entity(entity_id: str) -> dict[str, str]:
    """Delete an entity."""
    return {"id": entity_id}


async def update_openapi_entity(entity_id: str) -> dict[str, str]:
    """Update an entity."""
    return {"id": entity_id}


update_openapi_entity.__ayon_http_method__ = "PATCH"
update_openapi_entity.__ayon_http_path__ = "/api/entities/{entity_id}"


@pytest.mark.asyncio
async def test_search_and_schema_are_discovered_on_demand():
    provider = AyonDynamicToolProvider(create_curated_tools([get_project]))

    search = await provider.search_tools("get project")
    schema = await provider.get_tool_schema("get_project")

    assert search[0]["name"] == "get_project"
    assert schema["function"]["parameters"]["required"] == ["project_name"]


@pytest.mark.asyncio
async def test_mutation_schema_is_wrapped_once_on_repeated_calls():
    provider = AyonDynamicToolProvider(create_curated_tools([delete_entity]))

    # Snapshot: the provider must not hand out a schema it later changes.
    first = copy.deepcopy(await provider.get_tool_schema("delete_entity"))
    second = await provider.get_tool_schema("delete_entity")
    batch = await provider.get_tool_schemas(["delete_entity"])

    assert first == second
    assert batch["schemas"] == [first]
    parameters = first["function"]["parameters"]
    assert set(parameters["properties"]) == {"arguments", "confirm_mutation"}
    arguments = parameters["properties"]["arguments"]
    assert "arguments" not in arguments["properties"]
    assert "confirm_mutation" not in arguments["properties"]
    assert arguments["required"] == ["entity_id"]
    note = "This operation changes AYON data."
    assert first["function"]["description"].count(note) == 1


@pytest.mark.asyncio
async def test_mutating_tool_requires_explicit_confirmation():
    provider = AyonDynamicToolProvider(create_curated_tools([delete_entity]))

    blocked = await provider.call_tool("delete_entity", {"entity_id": "123"})
    executed = await provider.call_tool(
        "delete_entity",
        {"entity_id": "123", "confirm_mutation": True},
    )

    assert blocked["success"] is False
    assert "confirm_mutation=true" in blocked["error"]
    assert executed == {"success": True, "result": {"id": "123"}}


@pytest.mark.asyncio
async def test_openapi_mutation_requires_explicit_confirmation():
    provider = AyonDynamicToolProvider(
        create_curated_tools([update_openapi_entity])
    )

    blocked = await provider.call_tool(
        "update_openapi_entity", {"entity_id": "123"}
    )
    executed = await provider.call_tool(
        "update_openapi_entity",
        {"entity_id": "123", "confirm_mutation": True},
    )

    assert blocked["success"] is False
    assert executed == {"success": True, "result": {"id": "123"}}


@pytest.mark.asyncio
async def test_sync_tools_run_off_the_event_loop_as_the_caller():
    seen = {}

    def get_user_name() -> dict[str, str]:
        """Get the current user's name."""
        seen["thread"] = threading.get_ident()
        return {"name": get_global_ayon_as_user()}

    provider = AyonDynamicToolProvider(create_curated_tools([get_user_name]))

    try:
        set_global_ayon_as_user("alice")
        result = await provider.call_tool("get_user_name", {})
    finally:
        set_global_ayon_as_user(None)

    assert result == {"success": True, "result": {"name": "alice"}}
    assert seen["thread"] != threading.get_ident()


@pytest.mark.asyncio
async def test_list_tools_page_reports_remaining_tools():
    def make(index: int):
        def tool() -> None:
            """A numbered test tool."""

        tool.__name__ = f"tool_{index:02d}"
        return tool

    provider = AyonDynamicToolProvider(
        create_curated_tools([make(i) for i in range(5)])
    )

    first = await provider.list_tools_page(limit=2)
    last = await provider.list_tools_page(offset=4, limit=2)

    assert first["count"] == 2
    assert first["total_available"] == 5
    assert first["has_more"] is True
    assert first["next_offset"] == 2
    assert "offset=2" in first["hint"]
    assert [tool["name"] for tool in last["result"]] == ["tool_04"]
    assert last["has_more"] is False
    assert last["next_offset"] is None
    assert "hint" not in last
