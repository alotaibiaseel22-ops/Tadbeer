"""Unit tests: shared HTTP helper, retries and error messages (NFR-9, FR-13.2)."""

import httpx
import pytest
import respx

from app.integrations import http
from app.orchestrator.base import StageFailed

URL = "https://api.example.test/thing"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(http.asyncio, "sleep", fake_sleep)
    return waits


@respx.mock
async def test_success_returns_json():
    respx.get(URL).respond(200, json={"ok": True})
    async with httpx.AsyncClient() as client:
        assert await http.request_json(client, "GET", URL, service="Test") == {"ok": True}


@respx.mock
async def test_429_is_retried_using_retry_after(no_sleep):
    route = respx.get(URL)
    route.side_effect = [
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(200, json={"ok": True}),
    ]
    async with httpx.AsyncClient() as client:
        assert await http.request_json(client, "GET", URL, service="Test") == {"ok": True}
    assert route.call_count == 2
    assert no_sleep == [2.0]


@respx.mock
async def test_gives_up_after_four_attempts():
    route = respx.get(URL).respond(503, json={"message": "down"})
    async with httpx.AsyncClient() as client:
        with pytest.raises(StageFailed, match="Test returned 503: down"):
            await http.request_json(client, "GET", URL, service="Test")
    assert route.call_count == http.MAX_ATTEMPTS


@respx.mock
async def test_client_error_is_not_retried():
    route = respx.post(URL).respond(400, json={"err": "Bad list id"})
    async with httpx.AsyncClient() as client:
        with pytest.raises(StageFailed, match="Bad list id"):
            await http.request_json(client, "POST", URL, service="ClickUp")
    assert route.call_count == 1


@respx.mock
async def test_github_403_retried_only_when_rate_limited():
    plain = respx.get(URL + "/a").respond(403, json={"message": "Forbidden"})
    limited = respx.get(URL + "/b")
    limited.side_effect = [
        httpx.Response(403, json={"message": "API rate limit exceeded"}),
        httpx.Response(200, json={}),
    ]
    async with httpx.AsyncClient() as client:
        with pytest.raises(StageFailed):
            await http.request_json(client, "GET", URL + "/a", service="GitHub")
        await http.request_json(client, "GET", URL + "/b", service="GitHub")
    assert plain.call_count == 1 and limited.call_count == 2


def test_github_error_keeps_reason():
    response = httpx.Response(
        422,
        json={
            "message": "Repository creation failed.",
            "errors": [{"message": "name already exists"}],
        },
    )
    assert "name already exists" in http.error_message("GitHub", response)
