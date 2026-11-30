"""EXAMPLE domain logic: pure, no I/O. Replace with the service's real rules."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

MAX_TEXT = 280


class NewNote(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT)]


def normalise_text(text: str) -> str:
    """Collapse runs of whitespace; reject text that is empty once trimmed."""
    cleaned = " ".join(text.split())
    if not cleaned:
        raise ValueError("text is empty")
    return cleaned
