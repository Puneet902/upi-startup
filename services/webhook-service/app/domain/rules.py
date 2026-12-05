"""Request models and endpoint rules (webhook spec §2/§3)."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.domain.translate import PUBLIC_TYPES

MAX_ENDPOINTS = 16
EVENT_RETENTION_DAYS = 30
SECRET_GRACE_HOURS = 24
Description = Annotated[str, Field(max_length=255)]


def valid_event_types(types: list[str]) -> bool:
    """Non-empty, no duplicates, and either exactly ["*"] or a subset of the public types."""
    if not types or len(set(types)) != len(types):
        return False
    return types == ["*"] or all(t in PUBLIC_TYPES for t in types)


class CreateEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    enabled_events: list[str]
    description: Description | None = None


class UpdateEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str | None = None
    enabled_events: list[str] | None = None
    description: Description | None = None
    disabled: bool | None = None
