"""Resource permissions: may this user do this on this project or survey?

- ``guard.py``: ``PermissionGuard``, the whole decision.
- ``tokens.py``: ``Grant`` and the signed tokens that cache it between requests.
- ``repository.py``: ``get_grant``, the database lookup.
- ``before_send.py``: ``attach_permission_token``, sends fresh tokens to the client.

"""
