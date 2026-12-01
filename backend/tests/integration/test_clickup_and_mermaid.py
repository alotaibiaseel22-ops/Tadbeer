"""Integration tests: ClickUp publish + monitoring against a mocked ClickUp API, and
the real Node.js Mermaid parser shared with the dashboard (FR-8, FR-10, FR-7.2)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from app import mermaid
from app.integrations.clickup import BASE_URL, ClickUpClient
from app.models import Artifact, ArtifactKind, Run
from app.orchestrator import schedule
from app.orchestrator.stages import monitor
from app.schemas.wbs import WorkBreakdownStructure

WBS = WorkBreakdownStructure.model_validate(
    {
        "project_summary": "Campus events",
        "tasks": [
            {
                "id": "design-01",
                "phase": "Design",
                "name": "Design screens",
                "description": "d",
                "owner_role": "Designer",
                "estimate_days": 3,
                "depends_on": [],
                "constraints": [],
                "due_offset_days": 3,
            },
            {
                "id": "build-01",
                "phase": "Build",
                "name": "Build booking",
                "description": "d",
                "owner_role": "Developer",
                "estimate_days": 5,
                "depends_on": ["design-01"],
                "constraints": [],
                "due_offset_days": 8,
            },
        ],
    }
)


@respx.mock
async def test_publish_then_monitor_detects_slippage(monkeypatch):
    listing = respx.get(f"{BASE_URL}/list/L1/task")
    listing.respond(
        200, json={"tasks": [{"id": "old-1", "name": "Team's own task"}], "last_page": True}
    )
    created = iter(["cu-1", "cu-2"])
    create = respx.post(f"{BASE_URL}/list/L1/task").mock(
        side_effect=lambda req: httpx.Response(200, json={"id": next(created), "team_id": "T9"})
    )
    deps = respx.post(url__regex=rf"{BASE_URL}/task/.+/dependency").respond(200, json={})

    client = ClickUpClient(token="pk_test")
    url, preexisting = await client.publish_to_list("L1", WBS)
    assert create.call_count == 2 and deps.call_count == 1
    assert url == "https://app.clickup.com/T9/v/li/L1"
    assert preexisting == ["old-1"]
    payload = json.loads(create.calls[1].request.content)
    assert (
        payload["name"] == "Build booking" and "**Phase:** Build" in payload["markdown_description"]
    )
    assert json.loads(deps.calls[0].request.content) == {"depends_on": "cu-1"}

    run = Run(title="Campus Events")
    run.artifacts.append(
        Artifact(run_id=run.id, kind=ArtifactKind.WBS, name="WBS", data=WBS.model_dump())
    )
    run.clickup_list_id, run.clickup_tasks = "L1", client.published
    run.clickup_preexisting = preexisting

    late = datetime.now(UTC) - timedelta(days=2)
    planned_build = client.published["build-01"]["planned_due"]
    listing.respond(
        200,
        json={
            "last_page": True,
            "tasks": [
                {
                    "id": "cu-1",
                    "name": "Design screens",
                    "due_date": str(int(late.timestamp() * 1000)),
                    "status": {"status": "in progress", "type": "custom"},
                },
                {
                    "id": "cu-2",
                    "name": "Build booking",
                    "due_date": str(planned_build),
                    "status": {"status": "to do", "type": "custom"},
                },
                {"id": "old-1", "name": "Team's own task"},
            ],
        },
    )
    handed_over = []
    monkeypatch.setattr(schedule, "after_check", lambda r, opened: handed_over.extend(opened))

    assert await monitor.check_run(run, client) is True
    open_kinds = {(d.kind.value, d.task_id) for d in run.deviations if d.resolved_at is None}
    assert ("OVERDUE", "design-01") in open_kinds
    assert ("DEPENDENCY_LATE", "build-01") in open_kinds
    assert not any(d.kind.value == "TASK_ADDED" for d in run.deviations)
    assert {d.task_id for d in handed_over} >= {"design-01", "build-01"}

    handed_over.clear()
    await monitor.check_run(run, client)  # second check: nothing new to alert on
    assert handed_over == []


@respx.mock
async def test_due_dates_written_back_to_clickup():
    put = respx.put(f"{BASE_URL}/task/cu-1").respond(200, json={})
    failed = await ClickUpClient(token="pk_test").set_due_dates(
        {"cu-1": datetime(2026, 12, 1, tzinfo=UTC)}
    )
    assert failed == {}
    assert json.loads(put.calls[0].request.content)["due_date"] == int(
        datetime(2026, 12, 1, tzinfo=UTC).timestamp() * 1000
    )


VALID = [
    "flowchart TD\n  A[Student] --> B[Book seat]",
    "erDiagram\n  STUDENT ||--o{ BOOKING : makes",
    "sequenceDiagram\n  Student->>API: POST /bookings\n  API-->>Student: 201",
]
INVALID = ["flowchart TD\n  A --> ", "erDiagram\n  STUDENT ||--o{ : makes"]


def test_node_mermaid_parser_matches_dashboard():
    results = mermaid.parse_errors(VALID + INVALID)
    if results is None:
        pytest.skip("node or frontend/node_modules not available")
    assert results[: len(VALID)] == [None] * len(VALID)
    assert all(results[len(VALID) :])
