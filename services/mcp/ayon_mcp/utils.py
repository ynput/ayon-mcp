"""Helpers shared by tool implementations."""

from __future__ import annotations

from itertools import islice
from typing import Any, Iterable
from urllib.parse import quote

MAX_LIMIT = 500


def path_segment(value: Any, field: str) -> str:  # ruff: ignore[any-type]
    r"""Escape a caller-supplied name or id for use as one REST path segment.

    Tools pass names and ids to endpoints such as
    ``projects/{project_name}``. Guardrails and read-only mode decide by
    tool name, so a value that adds path segments, a query string or a
    ``..`` could make a tool reach an endpoint it was not meant to.

    Every character except letters, digits and ``_.-~`` is
    percent-escaped, so ``?``, ``#`` and ``%`` stay part of the segment.
    Studios may use names AYON's defaults would not, so nothing else is
    restricted. ``/`` and ``\`` are rejected rather than escaped: the AYON
    server decodes ``%2F`` before routing, so an escaped slash would still
    split the segment. ``.`` and ``..`` are rejected because servers and
    proxies resolve them as relative paths.

    Args:
        value: Caller-supplied argument.
        field: Argument name, for the error message.

    Returns:
        The escaped value. Names that need no escaping, which covers
        every valid AYON project name and entity id, come back unchanged.

    Raises:
        ValueError: If the value is not a non-empty string, is ``.`` or
            ``..``, or contains ``/`` or ``\``.

    """
    if not isinstance(value, str) or not value:
        msg = f"Invalid {field} {value!r}: expected a non-empty string."
        raise ValueError(msg)
    if value in {".", ".."} or "/" in value or "\\" in value:
        msg = (
            f"Invalid {field} {value!r}: it must not be '.' or '..' "
            "or contain '/' or '\\'."
        )
        raise ValueError(msg)
    return quote(value, safe="")


def collect(items: Iterable[dict[str, Any]], limit: int) -> dict[str, Any]:
    """Materialize up to ``limit`` items from a generator.

    Returns a dict with the items and a ``truncated`` flag so the model
    knows there were more results than it received.

    Args:
        items: Iterable of items to collect.
        limit: Maximum number of items to return (default 50, max 500).

    Returns:
        A dict with the following keys:
            - count: Number of items returned.
            - truncated: True if there were more items than the limit.
            - items: List of collected items (up to the limit).

    """
    limit = max(1, min(limit, MAX_LIMIT))
    result = list(islice(items, limit + 1))
    truncated = len(result) > limit
    if truncated:
        result = result[:limit]
    return {
        "count": len(result),
        "truncated": truncated,
        "items": result,
    }


def entity_fields(base: set[str], *, include_attrib: bool) -> set[str]:
    """Extend a default field set with attributes when requested.

    Args:
        base: Base set of fields to include.
        include_attrib: Whether to include the "attrib" field.

    Returns:
        A set of fields to request from the API,
        including "attrib" if requested.

    """
    fields = set(base)
    if include_attrib:
        # ayon_api expands "attrib" to all attribute fields.
        fields.add("attrib")
    return fields
