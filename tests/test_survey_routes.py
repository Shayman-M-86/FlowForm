"""The ported project and survey routes: each reaches its service through the
real application, middleware and permission guard, with the scope it declares."""

from uuid import UUID

import pytest

from app.api.guards.permissions.tokens import Grant
from app.models.schema.types import UserId

ACTOR = UserId(UUID(int=101))
HEADERS = {"Authorization": f"Bearer {ACTOR}"}
LINK = "00000000-0000-0000-0000-0000000000aa"
SUBJECT = "00000000-0000-0000-0000-0000000000bb"

# (method, path, body, service function, permission it needs, guard scope: survey id or None)
ROUTES = [
    ("GET", "/projects/1/surveys", None, "surveys.services.surveys.list_surveys", "survey:view", None),
    ("POST", "/projects/1/surveys", {"title": "Q", "visibility": "private"}, "surveys.services.surveys.create_survey", "survey:create", None),
    ("GET", "/projects/1/surveys/5", None, "surveys.services.surveys.get_survey", "survey:view", 5),
    ("PATCH", "/projects/1/surveys/5", {"title": "Q2"}, "surveys.services.surveys.update_survey", "survey:edit", 5),
    ("DELETE", "/projects/1/surveys/5", None, "surveys.services.surveys.delete_survey", "survey:delete", 5),
    ("GET", "/projects/1/surveys/5/versions", None, "surveys.services.versions.list_versions", "survey:view", 5),
    ("POST", "/projects/1/surveys/5/versions", None, "surveys.services.versions.create_version", "survey:create", 5),
    ("GET", "/projects/1/surveys/5/versions/2", None, "surveys.services.versions.get_version", "survey:view", 5),
    (
        "PUT",
        "/projects/1/surveys/5/versions/2/content",
        {"expected_revision": 0, "content": {"title": "Study", "sections": []}},
        "surveys.services.versions.save_content",
        "survey:edit",
        5,
    ),
    ("POST", "/projects/1/surveys/5/versions/2/publish", None, "surveys.services.versions.SurveyPublishService.publish_version", "survey:publish", 5),
    ("POST", "/projects/1/surveys/5/versions/2/archive", None, "surveys.services.versions.archive_version", "survey:archive", 5),
    ("GET", "/projects/1/survey-roles", None, "projects.services.roles.list_survey_roles", "project:manage_roles", None),
    ("POST", "/projects/1/survey-roles", {"name": "Reviewer"}, "projects.services.roles.create_survey_role", "project:manage_roles", None),
    ("PATCH", "/projects/1/survey-roles/3", {"name": "R"}, "projects.services.roles.update_survey_role", "project:manage_roles", None),
    ("DELETE", "/projects/1/survey-roles/3", None, "projects.services.roles.delete_survey_role", "project:manage_roles", None),
    ("GET", "/projects/1/surveys/5/members", None, "projects.services.members.list_survey_members", "project:manage_members", None),
    ("PUT", "/projects/1/surveys/5/members/4", {"role_id": 3}, "projects.services.members.set_survey_role", "project:manage_members", None),
    ("DELETE", "/projects/1/surveys/5/members/4", None, "projects.services.members.remove_survey_role", "project:manage_members", None),
    ("GET", "/projects/1/participants", None, "subjects.service.list_participants", "project:manage_members", None),
    ("POST", "/projects/1/participants", {"email": "a@b.io"}, "subjects.service.create_participant", "project:manage_members", None),
    (
        "PATCH",
        f"/projects/1/participants/{SUBJECT}",
        {"subject_code": "S1"},
        "subjects.service.update_participant",
        "project:manage_members",
        None,
    ),
    ("DELETE", f"/projects/1/participants/{SUBJECT}", None, "subjects.service.remove_participant", "project:manage_members", None),
    ("GET", "/projects/1/subjects", None, "subjects.service.list_subjects", "project:manage_members", None),
    ("GET", f"/projects/1/subjects/{SUBJECT}", None, "subjects.service.get_subject", "project:manage_members", None),
    ("PATCH", f"/projects/1/subjects/{SUBJECT}", {"subject_code": "S1"}, "subjects.service.update_subject", "project:manage_members", None),
]

LINK_ROUTES = [
    ("GET", "/projects/1/surveys/5/links", None, "list_links", "survey:view"),
    ("GET", f"/projects/1/surveys/5/links/{LINK}/url", None, "get_url", "survey:view"),
    ("POST", "/projects/1/surveys/5/links", {"name": "Wave 1"}, "create_link", "survey:edit"),
    ("PATCH", f"/projects/1/surveys/5/links/{LINK}", {"is_active": False}, "update_link", "survey:edit"),
    ("DELETE", f"/projects/1/surveys/5/links/{LINK}", None, "delete_link", "survey:edit"),
    ("POST", f"/projects/1/surveys/5/links/{LINK}/send-email", None, "send_email", "survey:edit"),
]


@pytest.fixture
def scopes(monkeypatch, granted):
    """The survey id each guard lookup was scoped to."""
    seen: list[int | None] = []

    async def get_grant(session, user_id, project_id, survey_id):
        seen.append(survey_id)
        return Grant(user_id=user_id, project_id=project_id, survey_id=survey_id, permissions=frozenset(granted))

    monkeypatch.setattr("app.api.guards.permissions.repository.get_grant", get_grant)
    return seen


def stub(monkeypatch, target: str) -> list[tuple]:
    calls: list[tuple] = []

    async def handler(*args):
        calls.append(args[1:])

    monkeypatch.setattr(f"app.features.{target}", handler)
    return calls


@pytest.mark.parametrize("method,path,body,target,permission,scope", ROUTES)
def test_route_reaches_its_service_with_the_declared_permission(
    feature_client, monkeypatch, granted, scopes, method, path, body, target, permission, scope
):
    calls = stub(monkeypatch, target)
    granted.add(permission)
    response = feature_client.request(method, path, headers=HEADERS, json=body)
    assert response.status_code < 300, response.text
    assert len(calls) == 1
    assert scopes == [scope]


@pytest.mark.parametrize("method,path,body,target,permission,scope", ROUTES)
def test_route_refuses_without_its_permission(feature_client, monkeypatch, granted, scopes, method, path, body, target, permission, scope):
    calls = stub(monkeypatch, target)
    granted.update({"project:edit", "submission:view"})
    assert feature_client.request(method, path, headers=HEADERS, json=body).status_code == 403
    assert calls == []


@pytest.mark.parametrize("method,path,body,name,permission", LINK_ROUTES)
def test_link_routes_reach_the_link_service(feature_client, monkeypatch, granted, method, path, body, name, permission):
    calls = stub(monkeypatch, f"surveys.services.links.SurveyLinkService.{name}")
    granted.add(permission)
    assert feature_client.request(method, path, headers=HEADERS, json=body).status_code < 300
    assert len(calls) == 1
    granted.clear()
    assert feature_client.request(method, path, headers=HEADERS, json=body).status_code == 403


def test_survey_permissions_need_only_a_user(feature_client, monkeypatch, scopes):
    calls = stub(monkeypatch, "surveys.services.surveys.get_my_permissions")
    assert feature_client.get("/projects/1/surveys/5/my-permissions", headers=HEADERS).status_code == 200
    assert calls == [(ACTOR, 1, 5)]
    assert scopes == []
    assert feature_client.get("/projects/1/surveys/5/my-permissions", headers={"Authorization": "Bearer machine"}).status_code == 403


def test_create_version_body_is_optional_and_carries_copy_from(feature_client, monkeypatch, granted):
    calls = stub(monkeypatch, "surveys.services.versions.create_version")
    granted.add("survey:create")
    feature_client.post("/projects/1/surveys/5/versions", headers=HEADERS)
    feature_client.post("/projects/1/surveys/5/versions", headers=HEADERS, json={"copy_from": 2})
    assert calls[0][2] is None
    assert calls[1][2].copy_from == 2


def test_listing_takes_paging_and_filters(feature_client, monkeypatch, granted):
    calls = stub(monkeypatch, "subjects.service.list_subjects")
    granted.add("project:manage_members")
    path = "/projects/1/subjects?canonical=all&is_participant=true&search=S&page=2&page_size=50"
    assert feature_client.get(path, headers=HEADERS).status_code == 200
    assert calls == [(1, "all", True, "S", 2, 50)]


@pytest.mark.parametrize(
    "method,path,body,permission",
    [
        ("POST", "/projects/1/surveys", {"title": "Q", "visibility": "public"}, "survey:create"),
        ("POST", "/projects/1/surveys", {"title": "Q", "visibility": "private", "public_slug": "q"}, "survey:create"),
        ("PATCH", "/projects/1/surveys/5", {"title": None}, "survey:edit"),
        ("PATCH", "/projects/1/surveys/5", {}, "survey:edit"),
        ("POST", "/projects/1/surveys/5/versions", {"copy_from": 0}, "survey:create"),
        ("PUT", "/projects/1/surveys/5/versions/2/content", {"expected_revision": -1, "content": {}}, "survey:edit"),
        ("GET", "/projects/1/surveys/5/versions/0", None, "survey:view"),
        ("POST", "/projects/1/surveys/5/links", {"name": "L", "expires_at": "2000-01-01T00:00:00Z"}, "survey:edit"),
        ("PUT", "/projects/1/surveys/5/members/4", {}, "project:manage_members"),
        ("POST", "/projects/1/participants", {"email": "not-an-email"}, "project:manage_members"),
        ("GET", "/projects/1/participants?page_size=101", None, "project:manage_members"),
        ("GET", "/projects/1/subjects?canonical=some", None, "project:manage_members"),
        ("PATCH", "/projects/1/participants/not-a-uuid", {"subject_code": "S"}, "project:manage_members"),
    ],
)
def test_requests_are_validated_at_the_boundary(feature_client, granted, method, path, body, permission):
    granted.add(permission)
    assert feature_client.request(method, path, headers=HEADERS, json=body).status_code in (400, 404)
