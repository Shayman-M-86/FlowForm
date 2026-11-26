import asyncio
import json
from itertools import count
from time import time
from typing import Any

import httpx
import jwt
import pytest
from auth0_api_python import VerifyAccessTokenError
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from litestar import Request, Router, get
from litestar.exceptions import ClientException
from litestar.params import FromPath
from litestar.testing import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.guards.permissions import tokens
from app.api.guards.permissions.guard import PermissionGuard
from app.api.guards.permissions.tokens import Grant
from app.core.app import create_app
from app.core.settings import Settings
from app.integrations.auth0.auth0 import create_auth0_client

ISSUER = "https://tenant.auth0.com/"
AUDIENCE = "https://api.flowform.test"
SECRET = "test-only-permission-signing-key-32-bytes"
HEADER = "FlowForm-Permission-Token"
next_id = count(1).__next__


def grant(subject, project_id, survey_id, permissions):
    return Grant(
        sub=subject,
        user_id=next_id(),
        project_id=project_id,
        survey_id=survey_id,
        permissions=frozenset(permissions),
    )


@pytest.fixture
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def access_token(key, **overrides):
    now = int(time())
    return jwt.encode(
        {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": "auth0|actor",
            "iat": now,
            "exp": now + 60,
            **overrides,
        },
        key,
        algorithm="RS256",
        headers={"kid": "current"},
    )


def jwks(key):
    return {
        "keys": [
            {
                "kid": "current",
                **json.loads(RSAAlgorithm.to_jwk(key.public_key())),
            }
        ]
    }


def test_sdk_verifies_signatures_claims_and_caches_discovery(key):
    calls = []

    def respond(request):
        calls.append(request)
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(
                200,
                json={"issuer": ISSUER, "jwks_uri": ISSUER + ".well-known/jwks.json"},
            )
        return httpx.Response(200, json=jwks(key))

    async def run():
        # Raw env-style inputs: pydantic coerces them, which type checkers cannot see.
        values: dict[str, Any] = {
            "core_database_url": "sqlite+aiosqlite:///:memory:",
            "response_database_url": "sqlite+aiosqlite:///:memory:",
            "auth0_issuer": ISSUER,
        }
        settings = Settings(
            **values,
            auth0_audience=AUDIENCE,
            permission_signing_secret=SecretStr(SECRET),
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            verifier = create_auth0_client(settings, client)
            for _ in range(3):
                claims = await verifier.verify_access_token(
                    access_token(key), required_claims=["sub"]
                )
                assert claims["sub"] == "auth0|actor"
            assert len(calls) == 2
            for overrides in (
                {"aud": "wrong"},
                {"iss": "https://wrong.example/"},
                {"exp": int(time()) - 1},
            ):
                with pytest.raises(VerifyAccessTokenError):
                    await verifier.verify_access_token(access_token(key, **overrides))
            with pytest.raises(VerifyAccessTokenError):
                await verifier.verify_access_token(
                    access_token(
                        rsa.generate_private_key(public_exponent=65537, key_size=2048)
                    )
                )
            assert len(calls) == 2

    asyncio.run(run())


@pytest.fixture
def configured_client(monkeypatch, key):
    original_client = httpx.AsyncClient
    provider = {"available": True}

    def respond(request):
        if not provider["available"]:
            raise httpx.ReadTimeout("Provider unavailable")
        return httpx.Response(
            200,
            json=(
                {"issuer": ISSUER, "jwks_uri": ISSUER + ".well-known/jwks.json"}
                if request.url.path.endswith("openid-configuration")
                else jwks(key)
            ),
        )

    def client_factory(**kwargs):
        return original_client(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr("app.core.container.httpx.AsyncClient", client_factory)

    class Lookup:
        """Stands in for ``repository.get_grant``."""

        calls = 0
        allowed = True
        provider: dict[str, bool]

        async def get_grant(self, session, subject, project_id, survey_id):
            self.calls += 1
            return grant(
                subject,
                project_id,
                survey_id,
                {"project:edit", "survey:view"} if self.allowed else set(),
            )

    lookup = Lookup()
    lookup.provider = provider
    monkeypatch.setattr(
        "app.api.guards.permissions.repository.get_grant", lookup.get_grant
    )
    # Raw env-style inputs: pydantic coerces them, which type checkers cannot see.
    # _env_file is a pydantic-settings init option outside the field signature.
    values: dict[str, Any] = {
        "_env_file": None,
        "auth0_issuer": ISSUER,
        "core_database_url": "sqlite+aiosqlite:///:memory:",
        "response_database_url": "sqlite+aiosqlite:///:memory:",
    }
    settings = Settings(
        **values,
        auth0_audience=AUDIENCE,
        permission_signing_secret=SecretStr(SECRET),
        cors_origins=["https://app.flowform.test"],
    )
    calls: list[int | str] = []

    survey = {"permission": "survey:view", "resource": "survey"}

    @get("/projects/{project_id:int}/surveys/{survey_id:int}", opt=survey)
    async def protected(
        project_id: FromPath[int], survey_id: FromPath[int]
    ) -> dict[str, bool]:
        calls.append(survey_id)
        return {"ok": True}

    @get(
        "/projects/{project_id:int}/surveys/{survey_id:int}/fresh",
        opt={**survey, "fresh": True},
    )
    async def fresh(
        project_id: FromPath[int], survey_id: FromPath[int]
    ) -> dict[str, bool]:
        return {"ok": True}

    @get("/projects/{project_id:int}/surveys/{survey_id:int}/failure", opt=survey)
    async def failure(project_id: FromPath[int], survey_id: FromPath[int]) -> None:
        raise ClientException("Feature error")

    @get(
        "/projects/{project_id:int}",
        opt={"permission": "project:edit", "resource": "project"},
    )
    async def project(
        project_id: FromPath[int], request: Request
    ) -> dict[str, str | None]:
        permission = request.state.permission
        return {
            "project_id": str(permission.project_id),
            "survey_id": permission.survey_id,
        }

    @get("/projects/{project_id:int}/undeclared")
    async def undeclared(project_id: FromPath[int]) -> None:
        calls.append("undeclared")

    # Probe routes sit under /probe so they don't collide with the real survey routes.
    guard = PermissionGuard(SecretStr(SECRET), async_sessionmaker())
    app = create_app(settings)
    app.register(
        Router(
            "/probe",
            route_handlers=[protected, fresh, failure, project, undeclared],
            guards=[guard],
        )
    )
    with TestClient(app) as client:
        yield client, lookup, calls


def test_request_authentication_and_permission_cache(configured_client, key):
    client, lookup, calls = configured_client
    path = f"/probe/projects/{next_id()}/surveys/{next_id()}"
    assert client.get(path).status_code == 401
    assert not calls
    headers = {
        "Authorization": "Bearer " + access_token(key),
        "Origin": "https://app.flowform.test",
    }
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert lookup.calls == 1
    assert response.headers["cache-control"] == "no-store"
    assert HEADER.lower() in response.headers["access-control-expose-headers"].lower()
    headers[HEADER] = response.headers[HEADER]
    assert client.get(path, headers=headers).status_code == 200
    assert lookup.calls == 1

    lookup.allowed = False
    response = client.get(path + "/fresh", headers=headers)
    assert response.status_code == 403
    assert HEADER not in response.headers
    assert lookup.calls == 2

    for bad_path in (f"/probe/projects/{next_id()}/surveys/{next_id()}", path):
        bad_headers = dict(headers)
        if bad_path == path:
            bad_headers["Authorization"] = "Bearer " + access_token(
                key, sub="auth0|other"
            )
        response = client.get(bad_path, headers=bad_headers)
        assert response.status_code == 403
        assert HEADER not in response.headers
    assert len(calls) == 2


def test_application_error_does_not_issue_token(configured_client, key):
    client, lookup, calls = configured_client
    response = client.get(
        f"/probe/projects/{next_id()}/surveys/{next_id()}/failure",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 400
    assert lookup.calls == 1
    assert HEADER not in response.headers


def test_permission_tokens_reject_wrong_purpose_expiry_and_claims():
    secret = SecretStr(SECRET)
    issued = grant("actor", next_id(), next_id(), {"survey:view"})
    token = tokens.issue(issued, secret)
    assert tokens.read(token, secret) == issued
    claims = jwt.decode(
        token, SECRET, algorithms=["HS256"], audience="flowform-permissions"
    )
    for changes in (
        {"exp": int(time()) - 1},
        {"exp": claims["iat"] + 301},
        {"permissions": "survey:view"},
        {"permissions": ["survey:unknown"]},
        {"permissions": [123]},
        {"permissions": None},
        {"permissions": {"survey:view": True}},
        {"user_id": "invalid"},
        {"user_id": "1"},
        {"user_id": True},
        {"project_id": None},
        {"survey_id": "invalid"},
        {"survey_id": False},
        {"purpose": "invitation"},
        {"aud": "wrong"},
        {"iss": "wrong"},
    ):
        changed_token = jwt.encode({**claims, **changes}, SECRET, algorithm="HS256")
        assert tokens.read(changed_token, secret) is None
    for missing in (
        "sub",
        "user_id",
        "project_id",
        "survey_id",
        "permissions",
        "iat",
        "exp",
        "purpose",
    ):
        incomplete = {name: value for name, value in claims.items() if name != missing}
        assert (
            tokens.read(jwt.encode(incomplete, SECRET, algorithm="HS256"), secret)
            is None
        )
    assert tokens.read(token + "corrupt", secret) is None
    assert tokens.read("x" * 16_385, secret) is None
    assert tokens.read(None, secret) is None


def test_token_bound_to_another_subject_or_resource_is_not_reused(
    configured_client, key
):
    client, lookup, calls = configured_client
    project_id, survey_id = next_id(), next_id()
    path = f"/probe/projects/{project_id}/surveys/{survey_id}"
    auth = {"Authorization": "Bearer " + access_token(key)}
    token = client.get(path, headers=auth).headers[HEADER]
    assert lookup.calls == 1

    reuse = {**auth, HEADER: token}
    assert client.get(path, headers=reuse).status_code == 200
    assert lookup.calls == 1

    other_subject = {
        "Authorization": "Bearer " + access_token(key, sub="auth0|other"),
        HEADER: token,
    }
    for other_path, headers in (
        (f"/probe/projects/{project_id}/surveys/{next_id()}", reuse),
        (f"/probe/projects/{project_id}", reuse),
        (path, other_subject),
    ):
        response = client.get(other_path, headers=headers)
        assert response.status_code == 200
        assert response.headers[HEADER] != token
    assert lookup.calls == 4


def test_provider_outage_does_not_execute_handler(configured_client, key):
    client, lookup, calls = configured_client

    lookup.provider["available"] = False
    response = client.get(
        f"/probe/projects/{next_id()}/surveys/{next_id()}",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 503
    assert HEADER not in response.headers
    assert not calls
    assert lookup.calls == 0


def test_project_guard_uses_typed_path_and_request_state(configured_client, key):
    client, lookup, calls = configured_client
    project_id = next_id()
    response = client.get(
        f"/probe/projects/{project_id}",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 200
    assert response.json() == {"project_id": str(project_id), "survey_id": None}
    assert lookup.calls == 1


def test_guarded_route_without_permission_declaration_fails_closed(
    configured_client, key
):
    client, lookup, calls = configured_client
    response = client.get(
        f"/probe/projects/{next_id()}/undeclared",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 500
    assert lookup.calls == 0
    assert not calls


def test_survey_route_is_guarded(configured_client, key):
    client, lookup, calls = configured_client
    project_id, survey_id = next_id(), next_id()
    path = f"/projects/{project_id}/surveys/{survey_id}"
    headers = {"Authorization": "Bearer " + access_token(key)}
    assert client.get(path).status_code == 401

    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"id": survey_id, "project_id": project_id}
    assert HEADER in response.headers
    assert lookup.calls == 1

    lookup.allowed = False
    assert client.get(path, headers=headers).status_code == 403


@pytest.mark.parametrize("subject", ["", None, 123, ["auth0|actor"]])
def test_invalid_subject_is_rejected_before_authorization(
    configured_client, key, subject
):
    client, lookup, calls = configured_client
    response = client.get(
        f"/probe/projects/{next_id()}/surveys/{next_id()}",
        headers={"Authorization": "Bearer " + access_token(key, sub=subject)},
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert HEADER not in response.headers
    assert lookup.calls == 0
    assert not calls


@pytest.mark.parametrize(
    "header", [None, "", "Basic token", "Bearer ", "Bearer " + "x" * 16_385]
)
def test_sdk_rejects_invalid_credentials(configured_client, header):
    client, lookup, calls = configured_client
    response = client.get(
        f"/probe/projects/{next_id()}/surveys/{next_id()}",
        headers={"Authorization": header} if header is not None else {},
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert lookup.calls == 0
    assert not calls


@pytest.mark.parametrize("prefix", ["bEaReR ", "Bearer   ", "Bearer\t"])
def test_sdk_parses_bearer_headers_and_exposes_identity(configured_client, key, prefix):
    client, lookup, calls = configured_client

    @get("/identity")
    async def identity(request: Request) -> dict[str, str]:
        return {"user": request.user, "subject": request.auth["sub"]}

    client.app.register(identity)
    response = client.get(
        "/identity",
        headers={"Authorization": prefix + access_token(key)},
    )
    assert response.status_code == 200
    assert response.json() == {"user": "auth0|actor", "subject": "auth0|actor"}
    assert lookup.calls == 0
