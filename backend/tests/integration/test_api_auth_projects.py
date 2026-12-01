"""Integration tests: dashboard API, accounts and projects through FastAPI (FR-1, FR-2)."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import projects as projects_api
from app.config import settings
from app.main import app


@pytest.fixture
async def http(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "users_file", tmp_path / "users.json")
    monkeypatch.setattr(settings, "projects_file", tmp_path / "projects.json")
    monkeypatch.setattr(settings, "allow_registration", True)

    async def no_link_check(project):  # the real one calls Slack, ClickUp and GitHub
        return []

    monkeypatch.setattr(projects_api, "check_project", no_link_check)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def register(http, name):
    r = await http.post(
        "/api/auth/register", json={"username": name, "password": "long-password-1"}
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


PROJECT = {
    "name": "Campus Events",
    "description": "Seat booking for campus events",
    "slack_channel_id": "https://acme.slack.com/archives/C0123ABCD45",
    "clickup_list_id": "901234567",
    "github_repo": "https://github.com/sara/demo",
}


async def test_register_login_and_profile(http):
    auth = await register(http, "sara")
    r = await http.post("/api/auth/login", json={"username": "sara", "password": "long-password-1"})
    assert r.status_code == 200 and r.json()["username"] == "sara"
    r = await http.patch("/api/auth/me", json={"full_name": "Sara A."}, headers=auth)
    assert r.status_code == 200 and r.json()["full_name"] == "Sara A."


async def test_wrong_password_and_duplicate_account(http):
    await register(http, "sara")
    r = await http.post("/api/auth/login", json={"username": "sara", "password": "nope-nope-nope"})
    assert r.status_code == 401
    r = await http.post(
        "/api/auth/register", json={"username": "SARA", "password": "long-password-2"}
    )
    assert r.status_code == 409


async def test_protected_endpoints_need_a_token(http, monkeypatch):
    assert (await http.get("/api/auth/me")).status_code == 401
    assert (await http.get("/api/projects")).status_code == 401
    monkeypatch.setattr(settings, "dashboard_auth", True)
    assert (await http.get("/api/runs")).status_code == 401
    auth = await register(http, "sara")
    assert (await http.get("/api/runs", headers=auth)).status_code == 200


async def test_change_password(http):
    auth = await register(http, "sara")
    r = await http.post(
        "/api/auth/me/password",
        headers=auth,
        json={"current_password": "long-password-1", "new_password": "new-password-22"},
    )
    assert r.status_code == 204
    r = await http.post("/api/auth/login", json={"username": "sara", "password": "new-password-22"})
    assert r.status_code == 200


async def test_project_lifecycle_and_link_normalisation(http):
    auth = await register(http, "sara")
    r = await http.post("/api/projects", json=PROJECT, headers=auth)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["slack_channel_id"] == "C0123ABCD45"
    assert body["github_repo"] == "sara/demo"
    pid = body["id"]
    r = await http.patch(f"/api/projects/{pid}", json={"name": "Campus Booking"}, headers=auth)
    assert r.json()["name"] == "Campus Booking"
    assert len((await http.get("/api/projects", headers=auth)).json()) == 1
    assert (await http.delete(f"/api/projects/{pid}", headers=auth)).status_code == 204


async def test_project_rules(http):
    owner = await register(http, "sara")
    other = await register(http, "omar")
    pid = (await http.post("/api/projects", json=PROJECT, headers=owner)).json()["id"]
    r = await http.post("/api/projects", json={**PROJECT, "name": "Copy"}, headers=other)
    assert r.status_code == 409  # a channel belongs to one project
    r = await http.post(
        "/api/projects", json={**PROJECT, "slack_channel_id": "general"}, headers=other
    )
    assert r.status_code == 400  # invalid link
    assert (await http.delete(f"/api/projects/{pid}", headers=other)).status_code == 403
