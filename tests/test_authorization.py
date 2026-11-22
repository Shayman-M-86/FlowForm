import asyncio
import json
from time import time
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from auth0_api_python import VerifyAccessTokenError
from cryptography.hazmat.primitives.asymmetric import rsa
from litestar import Request, get
from litestar.exceptions import ClientException
from litestar.params import FromPath
from litestar.testing import TestClient
from pydantic import SecretStr

from app.api.app import create_app
from app.api.security.authorization import Authorizer, require_permission
from app.api.security.tokens import PermissionSnapshot, PermissionTokens
from app.core.settings import Settings
from app.integrations.auth0 import create_auth0_client

ISSUER = "https://tenant.auth0.com/"
AUDIENCE = "https://api.flowform.test"
SECRET = "test-only-permission-signing-key-32-bytes"
HEADER = "FlowForm-Permission-Token"


def snapshot(subject, project_id, survey_id, permissions):
    return PermissionSnapshot(
        sub=subject,
        user_id=uuid4(),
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
                **json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())),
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
        settings = Settings(
            core_database_url=SecretStr("sqlite+aiosqlite:///:memory:"),
            response_database_url=SecretStr("sqlite+aiosqlite:///:memory:"),
            auth0_issuer=ISSUER,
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

    monkeypatch.setattr("app.api.app.httpx.AsyncClient", client_factory)

    class Resolver:
        calls = 0
        allowed = True

        async def resolve(self, subject, project_id, survey_id):
            self.calls += 1
            return snapshot(
                subject,
                project_id,
                survey_id,
                {"project:read", "survey:read"} if self.allowed else set(),
            )

    resolver = Resolver()
    resolver.provider = provider
    settings = Settings(
        _env_file=None,
        auth0_issuer=ISSUER,
        auth0_audience=AUDIENCE,
        permission_signing_secret=SecretStr(SECRET),
        cors_origins=["https://app.flowform.test"],
        core_database_url=SecretStr("sqlite+aiosqlite:///:memory:"),
        response_database_url=SecretStr("sqlite+aiosqlite:///:memory:"),
    )
    calls = []

    @get(
        "/projects/{project_id:uuid}/surveys/{survey_id:uuid}",
        guards=[require_permission("survey:read", resource="survey")],
    )
    async def protected(
        project_id: FromPath[UUID], survey_id: FromPath[UUID]
    ) -> dict[str, bool]:
        calls.append(survey_id)
        return {"ok": True}

    @get(
        "/projects/{project_id:uuid}/surveys/{survey_id:uuid}/fresh",
        guards=[require_permission("survey:read", resource="survey", fresh=True)],
    )
    async def fresh(
        project_id: FromPath[UUID], survey_id: FromPath[UUID]
    ) -> dict[str, bool]:
        return {"ok": True}

    @get(
        "/projects/{project_id:uuid}/surveys/{survey_id:uuid}/failure",
        guards=[require_permission("survey:read", resource="survey")],
    )
    async def failure(project_id: FromPath[UUID], survey_id: FromPath[UUID]) -> None:
        raise ClientException("Feature error")

    @get(
        "/projects/{project_id:uuid}",
        guards=[require_permission("project:read")],
    )
    async def project(
        project_id: FromPath[UUID], request: Request
    ) -> dict[str, str | None]:
        permission = request.state.permission
        return {
            "project_id": str(permission.project_id),
            "survey_id": permission.survey_id,
        }

    app = create_app(settings, permission_resolver=resolver)
    for handler in (protected, fresh, failure, project):
        app.register(handler)
    with TestClient(app) as client:
        yield client, resolver, calls


def test_request_authentication_and_permission_cache(configured_client, key):
    client, resolver, calls = configured_client
    path = f"/projects/{uuid4()}/surveys/{uuid4()}"
    assert client.get(path).status_code == 401
    assert not calls
    headers = {
        "Authorization": "Bearer " + access_token(key),
        "Origin": "https://app.flowform.test",
    }
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert resolver.calls == 1
    assert response.headers["cache-control"] == "no-store"
    assert HEADER.lower() in response.headers["access-control-expose-headers"].lower()
    headers[HEADER] = response.headers[HEADER]
    assert client.get(path, headers=headers).status_code == 200
    assert resolver.calls == 1

    resolver.allowed = False
    response = client.get(path + "/fresh", headers=headers)
    assert response.status_code == 403
    assert HEADER not in response.headers
    assert resolver.calls == 2

    for bad_path in (f"/projects/{uuid4()}/surveys/{uuid4()}", path):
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
    client, resolver, calls = configured_client
    response = client.get(
        f"/projects/{uuid4()}/surveys/{uuid4()}/failure",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 400
    assert resolver.calls == 1
    assert HEADER not in response.headers


def test_permission_tokens_reject_wrong_purpose_expiry_and_claims():
    tokens = PermissionTokens(SecretStr(SECRET))
    issued = snapshot("actor", uuid4(), uuid4(), {"survey:read"})
    token = tokens.issue(issued)
    assert tokens.read(token) == issued
    claims = jwt.decode(
        token, SECRET, algorithms=["HS256"], audience="flowform-permissions"
    )
    for changes in (
        {"exp": int(time()) - 1},
        {"exp": claims["iat"] + 301},
        {"permissions": "survey:read"},
        {"user_id": "invalid"},
        {"sub": ""},
        {"purpose": "invitation"},
        {"aud": "wrong"},
        {"iss": "wrong"},
    ):
        changed_token = jwt.encode({**claims, **changes}, SECRET, algorithm="HS256")
        assert tokens.read(changed_token) is None
    assert tokens.read(token + "corrupt") is None
    assert tokens.read("x" * 16_385) is None
    assert tokens.read(None) is None


def test_authorizer_ignores_tokens_bound_to_another_subject_or_resource():
    class Resolver:
        calls = 0

        async def resolve(self, subject, project_id, survey_id):
            self.calls += 1
            return snapshot(subject, project_id, survey_id, {"survey:read"})

    resolver = Resolver()
    authorizer = Authorizer(PermissionTokens(SecretStr(SECRET)), resolver)
    project_id, survey_id = uuid4(), uuid4()

    async def run():
        granted, token = await authorizer.authorize(
            "actor", project_id, survey_id, "survey:read"
        )
        assert token is not None and resolver.calls == 1

        cached, replacement = await authorizer.authorize(
            "actor", project_id, survey_id, "survey:read", token
        )
        assert cached == granted
        assert replacement is None and resolver.calls == 1

        for subject, other_survey in (
            ("other", survey_id),
            ("actor", uuid4()),
            ("actor", None),
        ):
            await authorizer.authorize(
                subject, project_id, other_survey, "survey:read", token
            )
        assert resolver.calls == 4

    asyncio.run(run())


def test_configuration_is_required_and_health_mode_is_explicit(health_settings):
    from litestar.exceptions import ImproperlyConfiguredException
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(_env_file=None, _env_prefix="MISSING_TEST_")

    settings = Settings(
        **health_settings,
        core_database_url=SecretStr("sqlite+aiosqlite:///:memory:"),
        response_database_url=SecretStr("sqlite+aiosqlite:///:memory:"),
    )
    with pytest.raises(ImproperlyConfiguredException):
        create_app(settings.model_copy(update={"app_mode": "api"}))

    @get("/protected", sync_to_thread=False)
    def protected() -> str:
        return "secret"

    app = create_app(settings)
    app.register(protected)
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/protected").status_code == 401


def test_provider_outage_does_not_execute_handler(configured_client, key):
    client, resolver, calls = configured_client

    resolver.provider["available"] = False
    response = client.get(
        f"/projects/{uuid4()}/surveys/{uuid4()}",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 503
    assert HEADER not in response.headers
    assert not calls
    assert resolver.calls == 0


def test_project_guard_uses_typed_path_and_request_state(configured_client, key):
    client, resolver, calls = configured_client
    project_id = uuid4()
    response = client.get(
        f"/projects/{project_id}",
        headers={"Authorization": "Bearer " + access_token(key)},
    )
    assert response.status_code == 200
    assert response.json() == {"project_id": str(project_id), "survey_id": None}
    assert resolver.calls == 1


@pytest.mark.parametrize(
    ("permission", "resource"), [("", "project"), ("survey:read", "invalid")]
)
def test_guard_configuration_is_validated_at_declaration(permission, resource):
    with pytest.raises(ValueError):
        require_permission(permission, resource=resource)


@pytest.mark.parametrize("subject", ["", None, 123, ["auth0|actor"]])
def test_invalid_subject_is_rejected_before_authorization(
    configured_client, key, subject
):
    client, resolver, calls = configured_client
    response = client.get(
        f"/projects/{uuid4()}/surveys/{uuid4()}",
        headers={"Authorization": "Bearer " + access_token(key, sub=subject)},
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert HEADER not in response.headers
    assert resolver.calls == 0
    assert not calls


@pytest.mark.parametrize(
    "header", [None, "", "Basic token", "Bearer ", "Bearer " + "x" * 16_385]
)
def test_sdk_rejects_invalid_credentials(configured_client, header):
    client, resolver, calls = configured_client
    response = client.get(
        f"/projects/{uuid4()}/surveys/{uuid4()}",
        headers={"Authorization": header} if header is not None else {},
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert resolver.calls == 0
    assert not calls


@pytest.mark.parametrize("prefix", ["bEaReR ", "Bearer   ", "Bearer\t"])
def test_sdk_parses_bearer_headers_and_exposes_identity(configured_client, key, prefix):
    client, resolver, calls = configured_client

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
    assert resolver.calls == 0
