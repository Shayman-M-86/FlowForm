"""Account identity participates only when the link requires authentication."""

from uuid import UUID

import pytest

from app.features.respondent.errors import AccountAssociationRequiredError, LinkAccountMismatchError, LinkAuthRequiredError
from app.features.respondent.services.identity import access_account
from app.models.schema.types import UserId
from tests.test_respondent_links import entry

USER, OTHER = UserId(UUID(int=1)), UserId(UUID(int=2))


@pytest.mark.parametrize("assigned", [False, True])
@pytest.mark.parametrize("caller", [None, USER])
def test_incidental_authentication_is_ignored(assigned, caller):
    link = entry(assigned=assigned, owner=OTHER if assigned else None)
    assert access_account(caller, link) is None


@pytest.mark.parametrize(
    "assigned,owner,caller,error",
    [
        (False, None, None, LinkAuthRequiredError),
        (True, None, USER, AccountAssociationRequiredError),
        (True, OTHER, USER, LinkAccountMismatchError),
        (True, USER, None, LinkAuthRequiredError),
        (True, USER, USER, None),
        (False, None, USER, None),
    ],
)
def test_required_authentication_uses_existing_associations(assigned, owner, caller, error):
    link = entry(True, assigned, owner)
    if error:
        with pytest.raises(error):
            access_account(caller, link)
    else:
        assert access_account(caller, link) == caller
