"""Rejection checks remain visible without being graded as continuing branches."""

from textwrap import dedent

import astroid
import pytest
from complexipy import code_complexity
from flowcheck.decisions import profile


def measure(source):
    source = dedent(source)
    return profile(astroid.parse(source).body[0]), code_complexity(source).functions[0].complexity


def test_independent_rejection_checks_are_reported_separately():
    found, raw = measure("""
    def check(value):
        if value is None:
            raise MissingError()
        if value.expired:
            raise ExpiredError()
        return value
    """)
    assert raw == 2
    assert found.cognitive == 0 and found.conditions == 2
    assert found.validation == 2 and found.paths == 1


def test_conditional_groups_of_preconditions_are_still_validation():
    found, raw = measure("""
    def check(link, user):
        if link.authenticated:
            if user is None:
                raise LoginError
            if user.id != link.user_id:
                raise OwnershipError
        return link
    """)
    assert raw > 0
    assert found.validation == 2 and found.conditions == 3
    assert found.cognitive == 0 and found.paths == 1


@pytest.mark.parametrize(
    "source",
    [
        """
    def choose(value):
        if value is None:
            return "empty"
        return "present"
    """,
        """
    def choose(value):
        if value.enabled:
            activate(value)
        else:
            deactivate(value)
    """,
        """
    def check(value):
        if modify(value):
            raise Error
    """,
        """
    async def check(value):
        if await modify(value):
            raise Error
    """,
        """
    def check(value):
        value.enabled = False
        if not value.enabled:
            raise Error
    """,
        """
    def check(items):
        items.append(1)
        if items:
            raise Error
    """,
        """
    def check(state):
        state = modify_state(state)
        if not state.valid:
            raise Error
    """,
        """
    def check(value):
        if not value.valid:
            raise Error(save(value))
    """,
    ],
)
def test_behaviour_and_state_dependent_checks_keep_their_cost(source):
    found, raw = measure(source)
    assert raw > 0 and found.cognitive == raw
    assert found.validation == 0 and found.conditions == 0
    assert found.paths >= 2


def test_nested_definitions_do_not_change_the_enclosing_profile():
    found, raw = measure("""
    def outer(value):
        def inner():
            if value is None:
                raise Error
        return inner
    """)
    assert found.validation == 0 and found.conditions == 0
    assert found.paths == 1


def test_unpacking_fresh_values_is_not_a_state_mutation():
    found, _ = measure("""
    def check(values):
        assigned, subject = values
        if assigned.user_id != subject.user_id:
            raise Error
        return subject
    """)
    assert found.validation == 1 and found.cognitive == 0
