"""Litestar route guards. Routers register one of these entry points:

- ``require_user``: any authenticated person; refuses machine tokens.
- ``require_optional_user``: a person or an anonymous caller; refuses machine tokens.
- ``require_permission``: a person holding the route's ``opt`` permission on
  the resource it names (``permissions/guard.py``).
- ``require_machine_scope``: only the configured Auth0 machine client, with
  the route's ``opt`` scope (``machine.py``).

``PERMISSIONS`` is the permission catalogue routes name in ``opt``, e.g.
``opt={"permission": PERMISSIONS.project.edit}``.
"""

from app.api.guards.machine import require_machine_scope
from app.api.guards.permissions.guard import require_permission
from app.api.guards.permissions.permission_set import PERMISSIONS
from app.api.guards.user import require_optional_user, require_user

__all__ = ["PERMISSIONS", "require_machine_scope", "require_optional_user", "require_permission", "require_user"]
