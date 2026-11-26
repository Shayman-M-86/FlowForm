"""Temporarily validate semantic regressions in this checkout, then restore it."""

import json

from flowcheck import git
from flowcheck.cli import report
from test_flowcheck import REPO_SOURCE, REPOSITORY
from test_semantics import ROUTES, SERVICE, append, route, shared_service


def setup(root, kind, variant):
    if kind == "validation":
        body = (
            "return SurveyRead.model_validate(data)"
            if variant == "incorrect"
            else "return data"
            if variant == "corrected"
            else "data.id = None\n    return SurveyRead.model_validate(data)"
        )
        append(root, SERVICE, "async def submit(data):\n    " + body + "\n")
        route(root, "return await service.submit(data)")
    elif kind == "retention":
        body = (
            "alias['session'] = value"
            if variant == "incorrect"
            else "return value"
            if variant == "corrected"
            else "alias['label'] = 'request processed'"
        )
        shared_service(
            root,
            "class SurveyService:\n    def __init__(self):\n        self.context = {}\n    async def submit(self, session):\n        stash(self.context, session)\ndef stash(context, value):\n    alias = context\n    "
            + body
            + "\n",
        )
        route(
            root,
            "return await surveys.submit(core_session)",
            "surveys: NamedDependency[service.SurveyService], core_session: NamedDependency[AsyncSession]",
        )
    elif kind == "cache":
        append(
            root,
            SERVICE,
            "class RequestService:\n    def __init__(self, session):\n        self.session = session\ndef provide_request_service(core_session):\n    return RequestService(core_session)\n",
        )
        container = root / "app/core/container.py"
        cached = variant != "corrected"
        target = (
            "provide_request_service" if variant != "necessary" else "provide_key_cache"
        )
        text = container.read_text().replace(
            'return {"key_cache": Provide(provide_key_cache, sync_to_thread=False)}',
            f'return {{"key_cache": Provide(provide_key_cache, sync_to_thread=False), "surveys": Provide({target}, use_cache={cached}, sync_to_thread=False)}}',
        )
        container.write_text(
            text
            + "\nfrom app.features.surveys.service import provide_request_service\n"
        )
        route(root, "return None", "surveys: NamedDependency[object]")
    elif kind == "fork":
        if variant == "incorrect":
            container = root / "app/core/container.py"
            container.write_text(
                container.read_text().replace(
                    "self.http = self.build_clients()",
                    "self.http = self.build_clients()\n        self.cache = SharedKeyCache('probe', 64)",
                )
                + "\nfrom flowform_cache import SharedKeyCache\n"
            )
    elif kind == "permission":
        body = (
            "return await repository.get_grant(session, grant.sub, grant.project_id, grant.survey_id)"
            if variant == "incorrect"
            else "return grant"
            if variant == "corrected"
            else "return await repository.get_grant(session, grant.sub, 999, grant.survey_id)"
        )
        append(
            root,
            SERVICE,
            "from app.api.guards.permissions import repository\nasync def submit(grant, session):\n    "
            + body
            + "\n",
        )
        route(
            root,
            "return await service.submit(request.state.permission, core_session)",
            "request: Request, core_session: NamedDependency[AsyncSession]",
        )
    elif kind == "guard":
        if variant != "corrected":
            composition = root / "app/api/routes.py"
            composition.write_text(
                composition.read_text().replace(
                    "guards=[permission_guard]", "guards=[]"
                )
            )
        if variant == "necessary":
            routes = root / ROUTES
            routes.write_text(
                routes.read_text().replace(
                    'opt={"permission": PERMISSIONS.survey.view, "resource": "survey"},',
                    "",
                )
            )
    elif kind == "read":
        middle = "await session.commit()\n    " if variant == "necessary" else ""
        second = (
            "second = first"
            if variant == "corrected"
            else "second = await repository.get(session, survey_id)"
        )
        append(
            root,
            SERVICE,
            "from app.features.surveys import repository\nasync def load(session, survey_id):\n    return await repository.get(session, survey_id)\nasync def submit(session, survey_id):\n    first = await load(session, survey_id)\n    "
            + middle
            + second
            + "\n    return first, second\n",
        )
        route(
            root,
            "return await service.submit(core_session, survey_id)",
            "core_session: NamedDependency[AsyncSession], survey_id: int",
        )


def main():
    root = REPOSITORY
    touched = [
        SERVICE,
        ROUTES,
        "app/core/container.py",
        "app/api/routes.py",
        "app/features/surveys/repository.py",
    ]
    originals = {
        name: (root / name).read_bytes() if (root / name).exists() else None
        for name in touched
    }
    status = git.git(root, "status", "--porcelain=v1", "-z")

    def restore():
        for name, original in originals.items():
            path = root / name
            if original is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(original)

    cases = [
        ("validation", "FF-R5-001"),
        ("retention", "FF-R2-003"),
        ("cache", "FF-R2-004"),
        ("fork", "FF-R2-005"),
        ("permission", "FF-R5-002"),
        ("guard", "FF-R5-004"),
        ("read", "FF-R6-001"),
    ]
    checks = []
    try:
        for kind, rule in cases:
            for variant in ("incorrect", "corrected", "necessary"):
                restore()
                (root / "app/features/surveys/repository.py").write_text(REPO_SOURCE)
                setup(root, kind, variant)
                result, _ = report(root, "diff", "HEAD", [])
                observed = [
                    item
                    for item in result["diagnostics"]["introduced"]
                    if item["rule"] == rule
                ]
                assert bool(observed) == (variant == "incorrect"), (
                    rule,
                    variant,
                    observed,
                )
                if observed:
                    assert observed[0]["evidence"] and observed[0]["line"] > 0
                checks.append({"rule": rule, "variant": variant, "passed": True})
    finally:
        restore()
    assert status == git.git(root, "status", "--porcelain=v1", "-z")
    assert all(
        ((root / name).read_bytes() if (root / name).exists() else None) == original
        for name, original in originals.items()
    )
    print(json.dumps({"checks": checks, "restored": True}, indent=2))


if __name__ == "__main__":
    main()
