"""Rules that stop administrators from raising their own or others' privileges. No I/O."""

from app.core.context import RequestContext

PLATFORM_ROLE = "platform_admin"


class NotAllowed(Exception):
    """The caller holds the endpoint permission but this particular change is refused."""


def check_may_modify_user(actor: RequestContext, target_roles: set[str], is_self: bool) -> None:
    if is_self:
        raise NotAllowed("You cannot change your own roles, clearance or status")
    if PLATFORM_ROLE in target_roles and not actor.is_platform_admin:
        raise NotAllowed("Only a platform administrator can change this account")


def check_may_grant(actor: RequestContext, role_names: set[str], clearance: int | None) -> None:
    if PLATFORM_ROLE in role_names and not actor.is_platform_admin:
        raise NotAllowed("Only a platform administrator can grant this role")
    if clearance is not None and clearance > actor.clearance:
        raise NotAllowed("You cannot grant a clearance above your own")


def check_role_permissions(actor: RequestContext, permissions: set[str]) -> None:
    missing = permissions - actor.permissions
    if missing:
        raise NotAllowed(f"You cannot grant permissions you do not hold: {sorted(missing)}")
