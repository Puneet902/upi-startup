"""Dashboard permission matrix (approved 2026-12-01; documented in
docs/02-services/identity-service.md §3).

Step-up (2FA within 10 minutes) is required for every action in `STEP_UP_ACTIONS` (identity spec
§3).
"""

from enum import StrEnum
from typing import get_args

from directupi_common.auth import Role

ROLES: tuple[Role, ...] = get_args(Role)


class Action(StrEnum):
    MANAGE_TEAM = "manage_team"
    TRANSFER_OWNERSHIP = "transfer_ownership"
    MANAGE_API_KEYS = "manage_api_keys"
    MANAGE_WEBHOOKS = "manage_webhooks"
    MANAGE_PAYEES_ADAPTERS = "manage_payees_adapters"
    RESOLVE_ATTENTION = "resolve_attention"
    READ_PAYMENTS = "read_payments"
    EXPORTS_INVOICES = "exports_invoices"
    MANAGE_SETTINGS = "manage_settings"


_ALL: frozenset[Role] = frozenset(ROLES)
PERMISSIONS: dict[Action, frozenset[Role]] = {
    Action.MANAGE_TEAM: frozenset({"owner", "admin"}),
    Action.TRANSFER_OWNERSHIP: frozenset({"owner"}),
    Action.MANAGE_API_KEYS: frozenset({"owner", "admin", "developer"}),
    Action.MANAGE_WEBHOOKS: frozenset({"owner", "admin", "developer"}),
    Action.MANAGE_PAYEES_ADAPTERS: frozenset({"owner", "admin"}),
    Action.RESOLVE_ATTENTION: frozenset({"owner", "admin", "finance"}),
    Action.READ_PAYMENTS: _ALL,
    Action.EXPORTS_INVOICES: frozenset({"owner", "admin", "finance"}),
    Action.MANAGE_SETTINGS: frozenset({"owner", "admin"}),
}
STEP_UP_ACTIONS: frozenset[Action] = frozenset(
    {
        Action.MANAGE_TEAM,
        Action.TRANSFER_OWNERSHIP,
        Action.MANAGE_API_KEYS,
        Action.MANAGE_WEBHOOKS,
        Action.MANAGE_PAYEES_ADAPTERS,
        Action.RESOLVE_ATTENTION,
    }
)


def can(role: str, action: Action) -> bool:
    return role in PERMISSIONS[action]


def can_assign(actor: str, target_role: str, current_role: str | None) -> bool:
    """Who may give `target_role` to someone currently holding `current_role` (None for an invite).
    Only an owner may grant, change or remove the owner role; admins manage everyone else."""
    if not can(actor, Action.MANAGE_TEAM) or target_role not in ROLES:
        return False
    if "owner" in (target_role, current_role):
        return actor == "owner"
    return True
