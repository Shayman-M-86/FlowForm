"""Seed the loopback API through the same publish and submit routes Studio uses."""

import os
import secrets
import sys

import httpx


def request(client, method, path, body=None):
    response = client.request(method, path, json=body)
    if response.is_error:
        raise SystemExit(f"{method} {path} failed ({response.status_code}): {response.json().get('detail')}")
    return response.json() if response.content else None


def publish(client):
    slug = "sample-" + secrets.token_hex(5)
    project = request(client, "POST", "/api/v1/projects", {"name": "Local sample", "slug": slug})
    surveys = f"/api/v1/projects/{project['id']}/surveys"
    survey = request(client, "POST", surveys, {"title": "Quick survey", "visibility": "general", "public_slug": slug})
    versions = f"{surveys}/{survey['id']}/versions"
    existing = request(client, "GET", versions)
    draft = existing[0] if existing else request(client, "POST", versions, {})
    version = f"{versions}/{draft['version_number']}"
    field = {
        "key": 1,
        "id": "feedback",
        "prompt": "Your feedback",
        "interaction": {"kind": "short_text"},
        "answerSpec": {"type": "string", "required": True},
    }
    section = {"id": "main", "title": "Questions", "blocks": [{"type": "input", "id": "question", "field": field}]}
    request(client, "PUT", version + "/content", {
        "content": {"title": "Quick survey", "sections": [section]},
        "expected_revision": draft["revision"],
    })
    request(client, "POST", version + "/publish")
    return slug


def submit(client, slug):
    resolved = request(client, "POST", "/public-surveys/resolve", {"public_slug": slug})
    session = request(client, "POST", "/submission-sessions", {"access_token": resolved["access"]["token"]})
    snapshot = request(client, "PUT", "/submission-sessions/current/snapshot", {
        "submission_token": session["submission_token"],
        "revision": "1",
        "answers": [{"field_key": 1, "state": "answered", "type": "string", "answer_value": "Local sample answer"}],
    })
    request(client, "POST", "/submission-sessions/current/complete", {
        "completion_token": session["completion_token"],
        "revision": snapshot["revision"],
    })


def main():
    base = "http://127.0.0.1:5000"
    mode = sys.argv[1]
    if mode not in {"core", "response", "both"}:
        raise SystemExit("Choose core, response or both")
    if mode == "response":
        if len(sys.argv) != 3 or not sys.argv[2].startswith("sample-"):
            raise SystemExit("Provide the sample slug printed by just sample core")
        slug = sys.argv[2]
    else:
        token = os.environ.get("FLOWFORM_DEV_ACCESS_TOKEN")
        if not token:
            raise SystemExit("Set FLOWFORM_DEV_ACCESS_TOKEN to your signed Studio development API access token.")
        with httpx.Client(base_url=base, headers={"Authorization": f"Bearer {token}"}, timeout=30, trust_env=False) as client:
            slug = publish(client)
        print(f"Published http://localhost:5174/s/{slug}", flush=True)
    if mode != "core":
        with httpx.Client(base_url=base + "/api/v1/respondent/", timeout=30, trust_env=False) as client:
            submit(client, slug)
        print("Sample response completed.")


if __name__ == "__main__":
    main()
