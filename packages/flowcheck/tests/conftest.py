"""Test contracts describe the specimen; production pins are tested separately."""

import json

import pytest
from flowcheck import cli
from flowcheck.semantic import contracts
from flowcheck.typeserver import TypeServer
from support import MINIMAL


@pytest.fixture(autouse=True)
def specimen_contracts(request, monkeypatch):
    if request.node.get_closest_marker("live_source"):
        return
    pins = json.loads((MINIMAL / "contracts.json").read_text())
    monkeypatch.setattr(contracts, "SECURITY_CONTRACTS", pins)
    # The specimens have no failure translation; a test that adds one pins it.
    monkeypatch.setattr(contracts, "TRANSLATION_CONTRACTS", {})
    monkeypatch.setattr(contracts, "TRANSLATION_UNITS", {})


@pytest.fixture(autouse=True)
def inferred_types_boundary(request, monkeypatch):
    """Unit scenarios supply no optional inferred types; integration opts in.

    Parsing, name resolution, annotations, semantic execution and every rule
    remain real. Pyrefly's wire protocol and inferred answers are exercised by
    test_typeserver and the explicitly marked integration tests.
    """
    if request.node.get_closest_marker("inferred_types"):
        return
    monkeypatch.setattr(TypeServer, "prepare", lambda self: None)
    monkeypatch.setattr(TypeServer, "_query", lambda self, node: None)

    def unexpected(self):
        pytest.fail("A unit scenario launched Pyrefly; mark an inference integration test explicitly")

    monkeypatch.setattr(TypeServer, "_launch", unexpected)


@pytest.fixture
def focused_cli(monkeypatch):
    """Keep real CLI, Git, providers and policy; select only the rules asserted."""
    original = cli.analyse_all

    def select(*rule_ids):
        def analyse(roots, selected, labels=None, suggestions=False, only=None, model=None):
            return original(roots, selected, labels, suggestions, only=frozenset(rule_ids) if only is None else only, model=model)

        monkeypatch.setattr(cli, "analyse_all", analyse)

    return select
