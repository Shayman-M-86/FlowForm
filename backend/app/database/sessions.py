"""The annotation for a route parameter that receives a database session.

The parameter's name selects the database: ``core_session`` or
``response_session``, the session dependency keys in config.py. A wrong name
fails at startup.

Keep this a plain assignment: Litestar 2 does not read the markers through a
PEP 695 ``type`` alias, so such a parameter would silently become a query
parameter. A separate alias per database would not bind the database either,
since only the parameter's name does.
"""

from litestar.di import NamedDependency
from litestar.params import SkipValidation
from sqlalchemy.ext.asyncio import AsyncSession

DbSession = NamedDependency[SkipValidation[AsyncSession]]
