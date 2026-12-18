"""AYON Actions: list and run the actions addons offer for a context.

Addons expose operations on a project or entities as actions, shown in the
web UI's action menu: launch a DCC, create the folder structure, apply a
template, run a server-side script. ``run_action`` can do anything an
action does, so it is classified as a write tool.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from typing import Any
from urllib.parse import urljoin

import httpx2

from ayon_mcp.client import get_global_ayon_client as api
from ayon_mcp.rest_client import get_global_rest_client

from .utils import _CamelModel

# ``ActionEntityType`` of the AYON server.
ACTION_ENTITY_TYPES = (
    "project",
    "folder",
    "task",
    "product",
    "version",
    "representation",
    "workfile",
    "list",
)

# Dynamic actions run addon code to decide whether they apply, so listing
# them can take longer than the REST client's default timeout.
LIST_TIMEOUT = 120.0

# AYON entity ids: 32 hex digits, optionally as a dashed UUID.
_ENTITY_ID = re.compile(r"^[0-9a-fA-F]{32}$|^[0-9a-fA-F-]{36}$")

# Form field types this server can't fill in for the user.
_UNSUPPORTED_FIELD_TYPES = frozenset({"file"})

# Where an entity type's subtype is stored, for those that have one.
_SUBTYPE_FIELDS = {
    "folder": "folderType",
    "task": "taskType",
    "product": "productType",
}


class ActionContextInfo(_CamelModel):
    """The context actions were listed or run for."""

    project_name: str
    entity_type: str
    entity_ids: list[str] | None = None
    entity_subtypes: list[str] | None = None


class ActionInfo(_CamelModel):
    """One action available for a context."""

    identifier: str
    label: str
    description: str | None = None
    group_label: str | None = None
    category: str | None = None
    addon_name: str
    addon_version: str
    variant: str | None = None


class ListActionsResponse(_CamelModel):
    """Actions available for a context."""

    context: ActionContextInfo
    count: int
    actions: list[ActionInfo]


class ActionForm(_CamelModel):
    """A form the action asks to fill in before it runs."""

    title: str | None = None
    submit_label: str | None = None
    # As AYON sends them (``name``, ``type``, ``label``, ``value``,
    # ``options``, ``required``, ...), plus ``supported``.
    fields: list[dict[str, Any]]


class RunActionResponse(_CamelModel):
    """Result of running an action, by AYON response type."""

    type: str
    success: bool
    message: str | None = None
    # ``navigate`` and ``redirect``: an absolute URL to show the user.
    # ``launcher``: the ``ayon-launcher://`` URI for the user to open.
    url: str | None = None
    form: ActionForm | None = None
    # ``query``: URL query parameters only the web UI applies.
    query: dict[str, Any] | None = None
    extra_clipboard: str | None = None
    extra_download: str | None = None
    next_step: str | None = None
    context: ActionContextInfo


def _check_entity_type(entity_type: str) -> None:
    if entity_type not in ACTION_ENTITY_TYPES:
        msg = (
            f"Unsupported entity_type {entity_type!r}. "
            f"Expected one of: {', '.join(ACTION_ENTITY_TYPES)}."
        )
        raise ValueError(msg)


def _split_entities(
    entity_type: str, entities: list[str]
) -> tuple[list[str], list[str]]:
    """Split entity references into ids and folder paths.

    Returns:
        The ids and the folder paths, each in the order given.

    Raises:
        ValueError: If a reference is neither an id nor, for folders,
            a folder path.

    """
    ids: list[str] = []
    paths: list[str] = []
    for reference in entities:
        if not isinstance(reference, str) or not reference.strip():
            msg = f"Invalid entity {reference!r}: expected an id or a path."
            raise ValueError(msg)
        entity = reference.strip()
        if _ENTITY_ID.match(entity):
            ids.append(entity.replace("-", "").lower())
        elif entity_type == "folder":
            paths.append(entity)
        else:
            msg = (
                f"Invalid {entity_type} id {entity!r}. Only folders can be "
                "given by path; look up the ids of other entities first."
            )
            raise ValueError(msg)
    return ids, paths


def _fetch_entities(
    project_name: str,
    entity_type: str,
    ids: list[str],
    paths: list[str],
) -> list[dict[str, Any]]:
    subtype_field = _SUBTYPE_FIELDS[entity_type]
    fields = {"id", subtype_field}
    client = api()
    # ayon_api returns only active entities by default; an action may be
    # run on an archived one the user named.
    if entity_type == "folder":
        fields.add("path")
        found: list[dict[str, Any]] = []
        if ids:
            found += client.get_folders(
                project_name, folder_ids=ids, fields=fields, active=None
            )
        if paths:
            found += client.get_folders(
                project_name, folder_paths=paths, fields=fields, active=None
            )
        return found
    if entity_type == "task":
        return list(client.get_tasks(
            project_name, task_ids=ids, fields=fields, active=None
        ))
    return list(client.get_products(
        project_name, product_ids=ids, fields=fields, active=None
    ))


def _resolve_context(
    project_name: str,
    entity_type: str,
    entities: list[str] | None,
) -> ActionContextInfo:
    """Build the action context, resolving folder paths and subtypes.

    Returns:
        The context, with entity ids and, where AYON knows them, the
        entities' subtypes (folder, task or product types).

    Raises:
        ValueError: If the arguments don't name existing entities.

    """
    _check_entity_type(entity_type)
    if not isinstance(project_name, str) or not project_name:
        msg = f"Invalid project_name {project_name!r}."
        raise ValueError(msg)
    if entity_type == "project":
        return ActionContextInfo(
            project_name=project_name, entity_type=entity_type
        )
    if not entities:
        msg = f"entities is required for entity_type {entity_type!r}."
        raise ValueError(msg)

    ids, paths = _split_entities(entity_type, entities)
    if entity_type not in _SUBTYPE_FIELDS:
        return ActionContextInfo(
            project_name=project_name,
            entity_type=entity_type,
            entity_ids=list(dict.fromkeys(ids)),
        )

    found = _fetch_entities(project_name, entity_type, ids, paths)
    found_ids = {entity["id"] for entity in found}
    found_paths = {entity.get("path") for entity in found}
    missing = [
        entity_id for entity_id in ids if entity_id not in found_ids
    ] + [
        path for path in paths
        if f"/{path.lstrip('/')}" not in found_paths
        and path not in found_paths
    ]
    if missing:
        msg = (
            f"No {entity_type} found in project {project_name!r} for: "
            f"{', '.join(missing)}."
        )
        raise ValueError(msg)

    subtype_field = _SUBTYPE_FIELDS[entity_type]
    return ActionContextInfo(
        project_name=project_name,
        entity_type=entity_type,
        entity_ids=list(dict.fromkeys(entity["id"] for entity in found)),
        entity_subtypes=sorted({
            entity[subtype_field]
            for entity in found
            if entity.get(subtype_field)
        }),
    )


def _default_variant() -> str:
    return api().get_default_settings_variant() or "production"


async def _prepare(
    project_name: str,
    entity_type: str,
    entities: list[str] | None,
    variant: str | None,
) -> tuple[ActionContextInfo, str]:
    """Resolve context and variant off the event loop (ayon_api blocks).

    Returns:
        The resolved context and the settings variant.

    """
    context = await asyncio.to_thread(
        _resolve_context, project_name, entity_type, entities
    )
    if variant is None:
        variant = await asyncio.to_thread(_default_variant)
    return context, variant


def _context_body(context: ActionContextInfo) -> dict[str, Any]:
    return context.model_dump(by_alias=True, exclude_none=True)


async def _post(path: str, **kwargs: Any) -> Any:  # ruff: ignore[any-type]
    """POST to AYON, turning HTTP errors into readable tool errors.

    Returns:
        The parsed response body.

    Raises:
        ValueError: If AYON answered with an error status.

    """
    try:
        return await get_global_rest_client().request("POST", path, **kwargs)
    except httpx2.HTTPStatusError as exc:
        detail = exc.response.text
        with contextlib.suppress(ValueError, AttributeError):
            detail = exc.response.json().get("detail") or detail
        msg = f"AYON answered {exc.response.status_code}: {detail}"
        raise ValueError(msg) from exc


async def list_actions(
    project_name: str,
    entity_type: str,
    entities: list[str] | None = None,
    variant: str | None = None,
) -> ListActionsResponse:
    """List the AYON actions available for a project or entities.

    These are the actions of the web UI's action menu: launching a DCC,
    creating folder structures, applying templates, running server-side
    operations. Run one with `run_action`, passing the same project,
    entity type and entities plus the action's addonName, addonVersion,
    identifier and variant.

    Args:
        project_name: Name of the project.
        entity_type: One of "project", "folder", "task", "product",
            "version", "representation", "workfile", "list".
        entities: Entity ids. Folders can also be given by path, e.g.
            "/film/sh020". Not used for "project".
        variant: Settings variant ("production", "staging" or a dev
            bundle); defaults to the server's default.

    Returns:
        ListActionsResponse: The resolved context and the actions, each
            with identifier, label, category and addon name/version.

    """
    context, variant = await _prepare(
        project_name, entity_type, entities, variant
    )
    result = await _post(
        "/api/actions/list",
        params={"mode": "all", "variant": variant},
        json=_context_body(context),
        timeout=LIST_TIMEOUT,
    )
    actions = [
        ActionInfo.model_validate(action)
        for action in (result or {}).get("actions", [])
    ]
    return ListActionsResponse(
        context=context, count=len(actions), actions=actions
    )


def _absolute(url: str | None) -> str | None:
    """Resolve a URI reference AYON returned against the public AYON URL.

    Relative references (``/projects/x``, ``projects/x``) point into the
    web UI; absolute and protocol-relative ones (``//host/file``) are kept
    pointing where they point.

    Returns:
        The absolute URL, or ``url`` itself when empty.

    """
    if not url:
        return url
    return urljoin(get_global_rest_client().public_url() + "/", url)


def _form(payload: dict[str, Any]) -> tuple[ActionForm, bool]:
    fields = []
    unsupported = False
    for field in payload.get("fields") or []:
        supported = field.get("type") not in _UNSUPPORTED_FIELD_TYPES
        unsupported = unsupported or not supported
        fields.append({**field, "supported": supported})
    form = ActionForm(
        title=payload.get("title"),
        submit_label=payload.get("submit_label"),
        fields=fields,
    )
    return form, unsupported


_NEXT_STEPS = {
    "form": (
        "The action needs input. Ask the user for the field values (or use "
        "the given values), then call run_action again with the same "
        "arguments and form_data={field name: value}, including hidden "
        "fields with their value. Label fields are text only."
    ),
    "launcher": (
        "Give the user this link to open: it starts the AYON launcher on "
        "their machine, which runs the action there. Nothing runs until "
        "they open it."
    ),
    "navigate": "Show the user this AYON page link.",
    "redirect": "Show the user this link.",
    "query": (
        "This response changes the page in the AYON web UI and has no "
        "effect here; report the message."
    ),
}

_UNSUPPORTED_FORM = (
    "The form has file fields, which this server can't upload. The user "
    "has to run this action in the AYON web UI."
)


def _response(
    result: dict[str, Any], context: ActionContextInfo
) -> RunActionResponse:
    response_type = result.get("type") or "simple"
    payload = result.get("payload") or {}
    form = None
    url = None
    next_step = _NEXT_STEPS.get(response_type)
    if response_type == "form":
        form, unsupported = _form(payload)
        if unsupported:
            next_step = _UNSUPPORTED_FORM
    elif response_type in {"navigate", "redirect"}:
        url = _absolute(payload.get("uri"))
    elif response_type == "launcher":
        url = payload.get("uri")
    return RunActionResponse(
        type=response_type,
        success=result.get("success", True),
        message=result.get("message"),
        url=url,
        form=form,
        query=payload.get("query") if response_type == "query" else None,
        extra_clipboard=payload.get("extra_clipboard"),
        extra_download=_absolute(payload.get("extra_download")),
        next_step=next_step,
        context=context,
    )


async def run_action(  # ruff: ignore[too-many-parameters, too-many-positional-parameters]
    project_name: str,
    entity_type: str,
    entities: list[str] | None,
    addon_name: str,
    addon_version: str,
    identifier: str,
    variant: str | None = None,
    form_data: dict[str, Any] | None = None,
) -> RunActionResponse:
    """Run an AYON action on a project or entities.

    Find actions with `list_actions` first and pass the same
    project_name, entity_type and entities, plus addonName, addonVersion,
    identifier and variant of the action. An action can change anything
    its addon decides, so run one only when the user asked for it.

    The result's `type` says what happened:
    - "form": the action needs input. Fill in `form.fields` (ask the user)
      and call run_action again with the same arguments and `form_data`.
    - "simple": done; see `success` and `message`.
    - "launcher": `url` is an ayon-launcher:// link the user opens on
      their own machine to run the action there.
    - "navigate" / "redirect": `url` is a link to show the user.
    - "query": only meaningful in the web UI.
    Follow `nextStep` when it is set.

    Args:
        project_name: Name of the project.
        entity_type: One of "project", "folder", "task", "product",
            "version", "representation", "workfile", "list".
        entities: Entity ids, or folder paths for folders. Not used for
            "project".
        addon_name: The action's addonName from `list_actions`.
        addon_version: The action's addonVersion from `list_actions`.
        identifier: The action's identifier from `list_actions`.
        variant: The action's variant from `list_actions`; defaults to
            the server's default settings variant.
        form_data: Values of the form the previous call returned, by
            field name.

    Returns:
        RunActionResponse: The typed result of the action.

    Raises:
        TypeError: If AYON's answer is not a JSON object.

    """
    context, variant = await _prepare(
        project_name, entity_type, entities, variant
    )
    body = _context_body(context)
    if form_data is not None:
        body["formData"] = form_data
    result = await _post(
        "/api/actions/execute",
        params={
            "addonName": addon_name,
            "addonVersion": addon_version,
            "identifier": identifier,
            "variant": variant,
        },
        json=body,
        timeout=LIST_TIMEOUT,
    )
    if not isinstance(result, dict):
        msg = f"Unexpected response from AYON: {result!r}"
        raise TypeError(msg)
    return _response(result, context)
