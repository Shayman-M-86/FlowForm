"""OpenAPI documentation derived from each route, so routes declare none of it.

``RouteDocumentation`` receives every route as it is registered and fills in,
for each handler:

* ``responses``: its error responses as problem details (``app/api/problems.py``);
* ``security``: whether it needs a bearer token, may take one, or takes none,
  from the opts the authentication middleware reads
  (``app/api/middleware/authentication.py``).

A handler's own ``responses`` entries and ``security`` win. Litestar builds the
schema on first use, after every route is registered.
"""

from litestar.plugins import ReceiveRoutePlugin
from litestar.routes import BaseRoute, HTTPRoute

from app.api.middleware.authentication import security_for
from app.api.problems import error_responses


class RouteDocumentation(ReceiveRoutePlugin):
    def receive_route(self, route: BaseRoute) -> None:
        if not isinstance(route, HTTPRoute):
            return
        for handler, kwargs_model in route.route_handler_map.values():
            responses = error_responses(handler, kwargs_model)
            responses.update(handler.responses or {})
            handler.responses = responses
            handler.security = handler.security or security_for(handler)
