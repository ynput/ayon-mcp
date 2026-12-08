"""Utility tools for MCP services."""
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class _CamelModel(BaseModel):
    """Base model that validates from and serializes to camelCase.

    ``serialize_by_alias`` keeps tool output camelCase: FastMCP 4 honors it
    per model when building results and output schemas, and uses field
    names when it is unset.
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        serialize_by_alias=True,
    )
