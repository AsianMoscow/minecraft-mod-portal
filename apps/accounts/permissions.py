"""Серверная матрица полномочий и публичный профиль (accounts.Identity.v1)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import wraps

from django.core.exceptions import PermissionDenied

# Права только для роли admin; неизвестное право всегда запрещено.
PERMISSION_MATRIX: dict[str, frozenset[str]] = {
    "catalog.manage": frozenset({"admin"}),
    "moderation.decide": frozenset({"admin"}),
    "backup.export": frozenset({"admin"}),
    "profile.view_self": frozenset({"user", "admin"}),
}


def has_permission(actor, permission: str) -> bool:
    if not getattr(actor, "is_authenticated", False):
        return False
    if not getattr(actor, "is_active", False):
        return False
    allowed_roles = PERMISSION_MATRIX.get(permission)
    if not allowed_roles:
        return False
    return getattr(actor, "role", None) in allowed_roles


def require_permission(actor, permission: str) -> bool:
    if not has_permission(actor, permission):
        raise PermissionDenied(f"Недостаточно прав: {permission}")
    return True


def permission_required(permission: str):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            require_permission(request.user, permission)
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


@dataclass(frozen=True)
class PublicProfile:
    id: int
    username: str
    date_joined: object


def get_public_profile(user_id: int) -> PublicProfile | None:
    from apps.accounts.models import User

    try:
        user = User.objects.only("id", "username", "date_joined").get(
            pk=user_id, is_active=True
        )
    except User.DoesNotExist:
        return None
    return PublicProfile(id=user.id, username=user.username, date_joined=user.date_joined)
