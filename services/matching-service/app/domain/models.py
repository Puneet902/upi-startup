"""Request models (Pydantic v2, unknown fields rejected: CLAUDE.md invariant 9)."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from directupi_common.ids import is_valid_id


def _order_id(value: str) -> str:
    if not is_valid_id(value, "ord"):
        raise ValueError("must be an ord_ ID")
    return value


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    decision: Literal["confirm_to_order", "reject", "mark_unrelated"]
    # Only for a case that does not name an order itself (unmatched, ambiguous).
    order_id: Annotated[str, AfterValidator(_order_id)] | None = None
    note: Annotated[str, Field(min_length=1, max_length=500)]
    # What happens to the order when the case is rejected; only `reject` takes it.
    order_outcome: Literal["expired", "cancelled"] | None = None
