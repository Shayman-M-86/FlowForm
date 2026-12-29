"""Check orchestration over a persistent model; Git comparisons remain isolated."""

import sqlite3

from flowcheck import timing
from flowcheck.repository import RepositoryModel


def check(root, selected, analyse, render, *, full=False, only=None):
    try:
        with RepositoryModel(root, full=full) as model:
            selection = {"providers": selected, "rules": sorted(only) if only is not None else None}
            with timing.measure("index.restore"):
                cached = model.cached_report(selection)
            if cached is not None:
                model.verify_inputs()
                model.published = True
                result, code = cached
                statistics = model.statistics()
                statistics["report_reused"] = True
            else:
                [(project, findings, suppressed)] = analyse([root], selected, model=model, only=only)
                result, code = render(project, findings, suppressed, selected)
                with timing.measure("index.publish"):
                    model.publish(project, selection, result, code)
                statistics = model.statistics()
                statistics["report_reused"] = False
            return {**result, "repository_model": statistics}, code
    except sqlite3.Error as exc:
        raise ValueError(f"FlowCheck index could not be read or updated: {exc}; use check --full to rebuild a damaged index") from exc
