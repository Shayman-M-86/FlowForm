"""Reachability shares inferred calls with behaviour analysis and includes tool roots."""

from textwrap import dedent

from flowcheck.project import Project
from flowcheck.rules import analyse
from support import write_sources


def test_inferred_receiver_calls_make_their_helpers_reachable(tmp_path, monkeypatch):
    root = write_sources(
        tmp_path,
        {
            "app/core/__init__.py": "",
            "app/core/app.py": dedent("""
                from app.features.demo.service import check

                def create_app():
                    return check(object())
            """),
            "app/features/__init__.py": "",
            "app/features/demo/__init__.py": "",
            "app/features/demo/service.py": dedent("""
                def _within(value):
                    return value

                def unused(value):
                    return value

                class Value:
                    def validate_against(self):
                        return _within(1)

                def check(payload):
                    value = payload.value
                    match value:
                        case Value():
                            return value.validate_against()
            """),
        },
    )
    project = Project(root)
    module = "app.features.demo.service"
    try:
        # Unit scenarios supply the inferred type; the real type-server protocol
        # is exercised separately by test_typeserver.
        monkeypatch.setattr(project.types, "symbols", lambda node: frozenset({f"{module}.Value"}) if node.as_string() == "value" else frozenset())
        graph = project.facts.graph
        assert graph.calls.has_edge(f"{module}.check", f"{module}.Value.validate_against")
        assert f"{module}._within" in graph.reachable
        assert f"{module}.unused" not in graph.reachable
        findings = analyse(project, {"FF-R8-001"})
        assert not any(finding.symbol == "_within" for finding in findings)
        assert any(finding.symbol == "unused" for finding in findings)
    finally:
        project.close()


def test_cleanup_cli_is_a_root_and_reaches_its_worker_and_repository(tmp_path):
    root = write_sources(
        tmp_path,
        {
            "app/core/__init__.py": "",
            "app/core/submission_cleanup.py": dedent("""
                import asyncio
                from app.workers.submission_cleanup import cleanup_batch

                async def run():
                    return await cleanup_batch()

                def main():
                    return asyncio.run(run())

                if __name__ == "__main__":
                    main()
            """),
            "app/workers/__init__.py": "",
            "app/workers/submission_cleanup.py": dedent("""
                from app.repositories.responses import delete_response

                async def cleanup_batch():
                    return await delete_response()
            """),
            "app/repositories/__init__.py": "",
            "app/repositories/responses.py": "async def delete_response():\n    return 1\n",
        },
    )
    project = Project(root)
    try:
        graph = project.facts.graph
        assert "app.core.submission_cleanup" in graph.roots
        assert {
            "app.core.submission_cleanup.main",
            "app.core.submission_cleanup.run",
            "app.workers.submission_cleanup.cleanup_batch",
            "app.repositories.responses.delete_response",
        } <= graph.reachable
        assert not analyse(project, {"FF-R8-001"})
    finally:
        project.close()
