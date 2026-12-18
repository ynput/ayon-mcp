"""Tool arguments that end up in REST paths must stay one path segment.

Values are percent-escaped; only those that escaping cannot keep in one
segment (``/`` and ``\\``, which the server decodes before routing, and
``.``/``..``) are rejected.
"""

from __future__ import annotations

from contextvars import copy_context
from typing import Any, Callable
from unittest.mock import MagicMock

import pytest

from ayon_mcp.client import set_global_ayon_client
from ayon_mcp.tools.attributes import set_attribute_description
from ayon_mcp.tools.entities import get_folder_hierarchy
from ayon_mcp.tools.events import get_event
from ayon_mcp.tools.projects import get_project
from ayon_mcp.tools.settings import get_addon_settings, set_addon_settings
from ayon_mcp.tools.write import (
    add_comment,
    create_entity,
    delete_entity,
    update_entity,
)
from ayon_mcp.utils import path_segment

ENTITY_ID = "0123456789abcdef0123456789abcdef"

BAD_VALUES = ["", ".", "..", "foo/bar", "../users", "foo\\bar", None, 1]


def _run(client: MagicMock, func: Callable[..., Any], **kwargs: Any) -> Any:
    def _call() -> Any:
        set_global_ayon_client(client)
        return func(**kwargs)

    return copy_context().run(_call)


@pytest.mark.parametrize(
    "value", ["my_project", ENTITY_ID, "core", "bidDays", "a.b-c~d", "..."])
def test_path_segment_keeps_plain_names_and_ids(value: str) -> None:
    assert path_segment(value, "field") == value


@pytest.mark.parametrize(
    ("value", "escaped"),
    [
        ("1.2.3-dev.1+build.5", "1.2.3-dev.1%2Bbuild.5"),
        ("demo?x=1", "demo%3Fx%3D1"),
        ("demo#x", "demo%23x"),
        ("foo%2Fbar", "foo%252Fbar"),
        ("my project", "my%20project"),
        ("line\n", "line%0A"),
        ("caf\u00e9", "caf%C3%A9"),
    ],
)
def test_path_segment_escapes_query_and_other_characters(
    value: str, escaped: str
) -> None:
    assert path_segment(value, "field") == escaped


@pytest.mark.parametrize("value", BAD_VALUES)
def test_path_segment_rejects_what_escaping_cannot_contain(
    value: Any,
) -> None:
    with pytest.raises(ValueError, match="Invalid field"):
        path_segment(value, "field")


# (tool, valid arguments, argument to break)
CASES = [
    (get_project, {"project_name": "demo"}, "project_name"),
    (get_folder_hierarchy, {"project_name": "demo"}, "project_name"),
    (get_event, {"event_id": ENTITY_ID}, "event_id"),
    (
        set_attribute_description,
        {"attribute_name": "bidDays", "description": "Days bid."},
        "attribute_name",
    ),
    *[
        (
            func,
            {"addon_name": "core", "addon_version": "1.0.0",
             "project_name": "demo", "variant": "production", **extra},
            argument,
        )
        for func, extra in (
            (get_addon_settings, {}),
            (set_addon_settings, {"settings": {}}),
        )
        for argument in ("addon_name", "addon_version", "project_name")
    ],
    *[
        (func, {"project_name": "demo", "entity_type": "task", **extra},
         argument)
        for func, extra, arguments in (
            (create_entity, {"data": {}}, ("project_name",)),
            (update_entity, {"entity_id": ENTITY_ID, "data": {}},
             ("project_name",)),
            (delete_entity, {"entity_id": ENTITY_ID}, ("project_name",)),
            (add_comment, {"entity_id": ENTITY_ID, "text": "hi"},
             ("project_name", "entity_id")),
        )
        for argument in arguments
    ],
]


@pytest.mark.parametrize(
    ("func", "arguments", "argument"),
    CASES,
    ids=[f"{case[0].__name__}-{case[2]}" for case in CASES],
)
@pytest.mark.parametrize("value", ["../../users", "..", "a/b", "a\\b"])
def test_tool_rejects_bad_path_argument_before_any_request(
    func: Callable[..., Any],
    arguments: dict[str, Any],
    argument: str,
    value: str,
) -> None:
    client = MagicMock()

    with pytest.raises(ValueError, match=f"Invalid {argument}"):
        _run(client, func, **{**arguments, argument: value})

    assert client.mock_calls == []


def test_add_comment_rejects_unknown_entity_type() -> None:
    client = MagicMock()

    with pytest.raises(RuntimeError, match="Unsupported entity_type"):
        _run(
            client,
            add_comment,
            project_name="demo",
            entity_type="task/../../users",
            entity_id=ENTITY_ID,
            text="hi",
        )

    assert client.mock_calls == []


def test_set_addon_settings_escapes_path_and_query() -> None:
    client = MagicMock()

    result = _run(
        client,
        set_addon_settings,
        addon_name="core",
        addon_version="1.0.0+dev",
        settings={"a": 1},
        project_name="demo?x",
        variant="staging&project=other",
    )

    client.raw_post.assert_called_once_with(
        "addons/core/1.0.0%2Bdev/settings/demo%3Fx"
        "?variant=staging%26project%3Dother",
        json={"a": 1},
    )
    assert result.addon == "core 1.0.0+dev"
    assert result.level == "project:demo?x"


def test_get_project_passes_escaped_name() -> None:
    client = MagicMock()
    client.get_project.return_value = {"name": "x"}

    _run(client, get_project, project_name="demo?x=1")

    client.get_project.assert_called_once_with("demo%3Fx%3D1")


def test_add_comment_escapes_path_arguments() -> None:
    client = MagicMock()
    client.create_activity.return_value = "a" * 32

    result = _run(
        client,
        add_comment,
        project_name="demo",
        entity_type="task",
        entity_id="id?x",
        text="hi",
    )

    client.create_activity.assert_called_once_with(
        "demo", "id%3Fx", "task", "comment", body="hi")
    assert result.entity_id == "id?x"


def test_update_entity_keeps_entity_id_in_body_unescaped() -> None:
    client = MagicMock()

    _run(
        client,
        update_entity,
        project_name="demo",
        entity_type="task",
        entity_id="id?x",
        data={"status": "Done"},
    )

    client.send_batch_operations.assert_called_once_with(
        "demo",
        [{
            "type": "update",
            "entityType": "task",
            "entityId": "id?x",
            "data": {"status": "Done"},
        }],
    )
