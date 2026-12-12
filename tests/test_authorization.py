import asyncio
import json
from itertools import count
from time import time
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import jwt
import pytest
from auth0_api_python import VerifyAccessTokenError
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from litestar import Request, Router, get, post
from litestar.exceptions import ClientException, PermissionDeniedException
from litestar.params import FromPath
from litestar.testing import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.guards.machine import MachineClientGuard, require_machine_scope
from app.api.guards.permissions import tokens
from app.api.guards.permissions.guard import PermissionGuard
from app.api.guards.permissions.tokens import Grant
from app.capabilities.survey_access.tokens import SurveyAccess
from app.capabilities.survey_invitations.tokens import SurveyInvitations
from app.core.app import create_app
from app.features.respondent.errors import LinkNotFoundError
from app.features.respondent.services import resolution as respondent_links
from app.integrations.auth0.auth0 import create_auth0_client
from app.models.schema.types import UserId
from tests.settings_values import make_settings

ISSUER = "https://tenant.auth0.com/"
AUDIENCE = "https://api.flowform.test"
SECRET = "test-only-permission-signing-key-32-bytes"
HEADER = "FlowForm-Permission-Token"
USER_CLAIM = "https://flow-form.com.au/user_id"
PROVISIONER = "provisioner-client-id"
ACTOR, OTHER = UserId(uuid4()), UserId(uuid4())
next_id = count(1).__next__


def grant(user_id, project_id, survey_id, permissions):
    return Grant(
        user_id=user_id,
        project_id=project_id,
        survey_id=survey_id,
        permissions=frozenset(permissions),
    )


@pytest.fixture
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def access_token(key, **overrides):
    """An Auth0 user access token; an override of None leaves that claim out."""
    now = int(time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "auth0|actor",
        USER_CLAIM: str(ACTOR),
        "iat": now,
        "exp": now + 60,
        **overrides,
    }
    return jwt.encode(
        {name: value for name, value in claims.items() if value is not None},
        key,
        algorithm="RS256",
        headers={"kid": "current"},
    )


def machine_token(key, **overrides):
    """An Auth0 client-credentials token, as the Post-Login Action obtains one."""
    return access_token(
        key,
        **{
            "sub": PROVISIONER + "@clients",
            "gty": "client-credentials",
            "azp": PROVISIONER,
            "scope": "users:provision",
            USER_CLAIM: None,
            **overrides,
        },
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
        settings = make_settings()  # the issuer is https://tenant.auth0.com/, ISSUER
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            verifier = create_auth0_client(settings, client)
            for _ in range(3):
                claims = await verifier.verify_access_token(access_token(key), required_claims=["sub"])
                assert claims["sub"] == "auth0|actor"
            assert len(calls) == 2
            for overrides in ({"iss": "https://wrong.example/"},):
                with pytest.raises(VerifyAccessTokenError):
                    await verifier.verify_access_token(access_token(key, **overrides))
            with pytest.raises(VerifyAccessTokenError):
                await verifier.verify_access_token(access_token(rsa.generate_private_key(public_exponent=65537, key_size=2048)))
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
                {"issuer": ISSUER, "jwks_uri": ISSUER + ".well-known/jwks.json"} if request.url.path.endswith("openid-configuration") else jwks(key)
            ),
        )

    def client_factory(**kwargs):
        return original_client(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr("app.core.app.httpx.AsyncClient", client_factory)

    class Lookup:
        """Stands in for ``repository.get_grant``."""

        calls = 0
        allowed = True
        provider: dict[str, bool]

        async def get_grant(self, session, user_id, project_id, survey_id):
            self.calls += 1
            return grant(
                user_id,
                project_id,
                survey_id,
                {"project:edit", "survey:view"} if self.allowed else set(),
            )

    lookup = Lookup()
    lookup.provider = provider
    monkeypatch.setattr("app.api.guards.permissions.repository.get_grant", lookup.get_grant)
    settings = make_settings(cors={"origins": ["https://app.flowform.test"]}, auth0={"provisioning_client_id": PROVISIONER})
    calls: list[int | str] = []

    survey = {"permission": "survey:view"}

    @get("/projects/{project_id:int}/surveys/{survey_id:int}", opt=survey)
    async def protected(project_id: FromPath[int], survey_id: FromPath[int]) -> dict[str, bool]:
        calls.append(survey_id)
        return {"ok": True}

    @get(
        "/projects/{project_id:int}/surveys/{survey_id:int}/fresh",
        opt={**survey, "fresh": True},
    )
    async def fresh(project_id: FromPath[int], survey_id: FromPath[int]) -> dict[str, bool]:
        return {"ok": True}

    @get("/projects/{project_id:int}/surveys/{survey_id:int}/failure", opt=survey)
    async def failure(project_id: FromPath[int], survey_id: FromPath[int]) -> None:
        raise ClientException("Feature error")

    @get(
        "/projects/{project_id:int}",
        opt={"permission": "project:edit"},
    )
    async def project(project_id: FromPath[int], request: Request) -> dict[str, str | None]:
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
            bad_headers["Authorization"] = "Bearer " + access_token(key, **{USER_CLAIM: str(OTHER)})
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


@pytest.mark.parametrize(
    "profile_type,payload",
    [
        (tokens.PermissionTokens, {"user_id": str(ACTOR), "project_id": 1, "survey_id": None, "permissions": ["survey:view"]}),
        (
            SurveyAccess,
            {
                "project_id": 1,
                "survey_id": 2,
                "version_id": 3,
                "identity": {
                    "subject_id": str(ACTOR),
                    "subject_code": "subject",
                    "operation": {"action": "reuse", "user_id": None, "expected_owner": None},
                },
                "response_store_id": 4,
                "assigned_subject_id": None,
                "link_id": None,
                "single_use": False,
                "key_version": 1,
                "public_keys_digest": "digest",
                "answer_definitions": "compiled",
            },
        ),
        (
            SurveyInvitations,
            {"link_id": str(ACTOR), "project_id": 1, "survey_id": 2, "link_type": "general", "subject_id": None, "welcome": "digest"},
        ),
    ],
)
def test_local_jwt_profiles_enforce_the_same_boundary(profile_type, payload):
    profile = profile_type(SecretStr(SECRET))
    assert isinstance(profile.key, bytes)
    token = profile.sign(payload, expires_at=int(time()) + 300)
    assert profile.verify(token)
    for other in (tokens.PermissionTokens, SurveyAccess, SurveyInvitations):
        if other is not profile_type:
            with pytest.raises(other.invalid_error):
                other(SecretStr(SECRET)).verify(token)
    claims = jwt.decode(token, profile.key, algorithms=["HS256"], audience=profile.audience)
    headers = {"typ": profile.media_type}
    changes = [
        {"iss": "wrong"},
        {"aud": "other"},
    ]
    if isinstance(profile, tokens.PermissionTokens):
        assert profile.read(token) == profile.verify(token)
        assert profile.read(None) is None and profile.read(token + "corrupt") is None
        changes += [{"permissions": value} for value in ("survey:view", ["survey:unknown"], [123], None, {"survey:view": True})]
        changes += [{"user_id": value} for value in ("invalid", "1", 1, True)]
        changes += [{"project_id": None}, {"survey_id": "invalid"}, {"survey_id": False}]
    changes += [{"exp": 1}]
    for change in changes:
        with pytest.raises(profile.invalid_error):
            profile.verify(jwt.encode(claims | change, profile.key, algorithm="HS256", headers=headers))
    for name in claims:
        with pytest.raises(profile.invalid_error):
            profile.verify(jwt.encode({k: v for k, v in claims.items() if k != name}, profile.key, algorithm="HS256", headers=headers))
    for header in ({"typ": "JWT"}, {"typ": "other"}):
        assert profile.verify(jwt.encode(claims, profile.key, algorithm="HS256", headers=header))
    for invalid in (token + "corrupt", "malformed"):
        with pytest.raises(profile.invalid_error):
            profile.verify(invalid)


def test_token_bound_to_another_subject_or_resource_is_not_reused(configured_client, key):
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
        "Authorization": "Bearer " + access_token(key, **{USER_CLAIM: str(OTHER)}),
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


def test_guarded_route_without_permission_declaration_fails_closed(configured_client, key):
    client, lookup, calls = configured_client
    response = client.get(
        f"/probe/projects/{next_id()}/undeclared",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 500
    assert lookup.calls == 0
    assert not calls


def test_survey_route_is_guarded(configured_client, key, monkeypatch):
    client, lookup, calls = configured_client
    project_id, survey_id = next_id(), next_id()

    async def get_survey(session, project_id, survey_id):
        return {"id": survey_id, "project_id": project_id}

    monkeypatch.setattr("app.features.surveys.services.surveys.get_survey", get_survey)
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
def test_invalid_subject_is_rejected_before_authorization(configured_client, key, subject):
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


@pytest.mark.parametrize("header", [None, "", "Basic token", "Bearer ", "Bearer " + "x" * 16_385])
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
        return {"user": str(request.user), "subject": request.auth["sub"]}

    client.app.register(identity)
    response = client.get(
        "/identity",
        headers={"Authorization": prefix + access_token(key)},
    )
    assert response.status_code == 200
    assert response.json() == {"user": str(ACTOR), "subject": "auth0|actor"}
    assert lookup.calls == 0


@pytest.mark.parametrize("value", [None, "", "not-a-uuid", 123, [str(ACTOR)]])
def test_user_token_without_a_valid_user_claim_is_rejected(configured_client, key, value):
    client, lookup, calls = configured_client
    response = client.get(
        f"/probe/projects/{next_id()}/surveys/{next_id()}",
        headers={"Authorization": "Bearer " + access_token(key, **{USER_CLAIM: value})},
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert lookup.calls == 0
    assert not calls


def test_machine_token_has_no_user_and_is_refused_by_the_permission_guard(configured_client, key):
    client, lookup, calls = configured_client
    response = client.get(
        f"/probe/projects/{next_id()}/surveys/{next_id()}",
        headers={"Authorization": "Bearer " + machine_token(key)},
    )
    assert response.status_code == 403
    assert lookup.calls == 0
    assert not calls


def test_machine_client_guard_admits_only_the_configured_client_with_the_scope(configured_client, key):
    client, lookup, calls = configured_client

    @post("/check", status_code=200, opt={"scope": "users:provision"})
    async def check() -> None:
        calls.append("service")

    @post("/undeclared", status_code=200)
    async def undeclared() -> None:
        calls.append("undeclared")

    client.app.register(Router("/machine-probe", route_handlers=[check, undeclared], guards=[require_machine_scope]))

    def status(token: str | None, path: str = "/machine-probe/check") -> int:
        headers = {"Authorization": "Bearer " + token} if token else {}
        return client.post(path, headers=headers).status_code

    assert status(machine_token(key)) == 200
    assert status(machine_token(key, scope="users:read users:provision")) == 200
    assert status(None) == 401
    for token in (
        access_token(key),  # a user, even with the scope
        access_token(key, scope="users:provision"),
        machine_token(key, azp="another-client"),
        machine_token(key, scope="users:read"),
        machine_token(key, scope=None),
        machine_token(key, gty=None),  # then it is a user token without a user claim
    ):
        assert status(token) in (401, 403)
    assert status(machine_token(key), "/machine-probe/undeclared") == 500
    assert calls == ["service", "service"]


def test_machine_client_guard_without_a_configured_client_refuses_everything():
    guard = MachineClientGuard(None)
    connection: Any = SimpleNamespace(auth={"gty": "client-credentials", "azp": None, "scope": "users:provision"})
    handler: Any = SimpleNamespace(opt={"scope": "users:provision"})
    with pytest.raises(PermissionDeniedException):
        guard(connection, handler)


def test_provisioning_returns_the_user_id_for_the_action(configured_client, key, monkeypatch):
    client, lookup, calls = configured_client
    users: dict[str, UserId] = {}

    async def create_or_get_user(session, user):
        return users.setdefault(user.auth0_user_id, UserId(uuid4()))

    monkeypatch.setattr("app.features.account.repository.create_or_get_user", create_or_get_user)
    body = {"auth0_user_id": "auth0|new", "email": "new@x.io", "email_verified": True}
    machine = {"Authorization": "Bearer " + machine_token(key)}

    first = client.post("/users/provision", json=body, headers=machine)
    assert first.status_code == 200
    assert first.json() == {"user_id": str(users["auth0|new"])}
    # Repeated sign-ins, or a retried Action, get the same user.
    assert client.post("/users/provision", json=body, headers=machine).json() == first.json()
    assert len(users) == 1

    assert client.post("/users/provision", json=body, headers={"Authorization": "Bearer " + access_token(key)}).status_code == 403
    assert client.post("/users/provision", json={**body, "email": "not-an-email"}, headers=machine).status_code == 400
    assert len(users) == 1


@pytest.mark.parametrize("credentials", ["anonymous", "user", "expired", "wrong_audience", "bad_signature", "machine", "outage"])
def test_optional_respondent_authentication_still_validates_supplied_tokens(configured_client, key, monkeypatch, credentials):
    client, lookup, _ = configured_client
    reached = []

    async def resolve_link(self, session, user_id, cache, invitation, recognition_token):
        reached.append(user_id)
        raise LinkNotFoundError

    monkeypatch.setattr(respondent_links.RespondentLinkService, "resolve_link", resolve_link)
    token = access_token(key)
    expected = 404
    if credentials == "expired":
        token, expected = access_token(key, exp=int(time()) - 1), 401
    elif credentials == "wrong_audience":
        token, expected = access_token(key, aud="other-api"), 401
    elif credentials == "bad_signature":
        token, expected = access_token(rsa.generate_private_key(public_exponent=65537, key_size=2048)), 401
    elif credentials == "machine":
        token, expected = machine_token(key), 403
    elif credentials == "outage":
        lookup.provider["available"], expected = False, 503
    headers = {} if credentials == "anonymous" else {"Authorization": "Bearer " + token}
    response = client.post("/respondent/links/resolve", json={"invitation": "a.b.c"}, headers=headers)
    assert response.status_code == expected
    assert reached == ([None if credentials == "anonymous" else ACTOR] if expected == 404 else [])
