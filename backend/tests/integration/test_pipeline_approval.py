"""Integration tests: Slack handlers + engine + dashboard API on one run (FR-3, FR-5).

The agents are replaced by fake stages and Slack by a recording client; every
other component (engine, Slack module, FastAPI routes, approval records) is real.
"""

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from app.integrations import slack
from app.main import app
from app.models import ApprovalDecision, ArtifactKind, StageKind, StageStatus
from app.orchestrator import engine
from app.orchestrator.base import ProducedArtifact, StageResult

DATA = {
    StageKind.INGEST: (
        ArtifactKind.REQUIREMENTS,
        {
            "project_name": "Campus Events",
            "goal": "Book seats",
            "features": [{"title": "Book a seat", "priority": "MUST"}],
            "non_functional": ["mobile"],
            "constraints": [],
            "out_of_scope": ["payments"],
            "open_questions": [],
        },
    ),
    StageKind.PLAN: (
        ArtifactKind.PLAN,
        {
            "executive_summary": "s",
            "phases": [{"name": "Build", "estimated_duration_days": 10}],
            "risks": [],
            "estimated_total_days": 10,
        },
    ),
    StageKind.WBS: (
        ArtifactKind.WBS,
        {
            "project_summary": "x",
            "tasks": [{"id": "a", "name": "Build booking", "estimate_days": 2, "depends_on": []}],
        },
    ),
    StageKind.DESIGN: (ArtifactKind.DIAGRAM, {"kind": "ERD", "title": "ERD"}),
    StageKind.PROTOTYPE: (
        ArtifactKind.PROTOTYPE_FILES,
        {"app_name": "Campus Events", "tagline": "t", "screens": [{"name": "Home"}]},
    ),
    StageKind.DONE: (ArtifactKind.SUMMARY, {}),
}


class FakeStage:
    def __init__(self, kind):
        self.kind = kind

    async def run(self, ctx):
        art, data = DATA[self.kind]
        return StageResult(
            artifacts=[ProducedArtifact(kind=art, name=self.kind.value, data=data)],
            summary=f"{self.kind} done",
        )


class FakeSlack:
    def __init__(self):
        self.posts, self.updates, self.ephemeral, self.views = [], [], [], []

    async def chat_postMessage(self, **kw):
        self.posts.append(kw)
        return {"ts": str(len(self.posts))}

    async def chat_update(self, **kw):
        self.updates.append(kw)

    async def chat_postEphemeral(self, **kw):
        self.ephemeral.append(kw)

    async def views_open(self, **kw):
        self.views.append(kw)


@pytest.fixture
def fake(monkeypatch):
    client = FakeSlack()
    monkeypatch.setattr(engine, "REGISTRY", {k: FakeStage(k) for k in engine.REGISTRY})
    monkeypatch.setattr(slack, "app", type("FakeApp", (), {"client": client})())
    return client


def status(run, kind):
    return next(s for s in run.stages if s.kind == kind).status


async def settle(run_id):
    for _ in range(200):
        run = await engine.load_run(run_id)
        if run.status not in ("PENDING", "RUNNING"):
            return run
        await asyncio.sleep(0.02)
    raise AssertionError("run did not settle")


def buttons(post):
    actions = [b for b in post.get("blocks", []) if b["type"] == "actions"]
    return actions[0]["elements"] if actions else []


@pytest.fixture
async def http():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_plan_is_approved_in_slack_only(fake, http):
    run = await engine.create_run(title="Campus Events", slack_channel_id="C1")
    await slack.run_pipeline(run.id, "C1", None, fake)
    assert status(run, StageKind.INGEST) == StageStatus.COMPLETE  # not gated
    assert status(run, StageKind.PLAN) == StageStatus.AWAITING_APPROVAL
    cards = [p for p in fake.posts if p.get("blocks")]
    assert len(cards) == 1
    assert [e["action_id"] for e in buttons(cards[0])] == ["stage_approve", "stage_request_changes"]
    for stage in ("INGEST", "PLAN"):
        r = await http.post(f"/api/runs/{run.id}/approve", json={"stage": stage})
        assert r.status_code == 409
    r = await http.post(f"/api/runs/{run.id}/rerun", json={"stage": "PLAN", "feedback": "x"})
    assert r.status_code == 409


async def test_full_run_with_dashboard_approvals_and_change_request(fake, http):
    run = await engine.create_run(title="Campus Events", slack_channel_id="C1")
    await slack.run_pipeline(run.id, "C1", None, fake)
    await engine.mark_stage_approved(run.id, StageKind.PLAN)  # what the Slack button does
    await slack.run_pipeline(run.id, "C1", None, fake)
    assert status(run, StageKind.WBS) == StageStatus.AWAITING_APPROVAL
    link = buttons(fake.posts[-1])
    assert len(link) == 1 and link[0]["url"].endswith("/wbs")

    r = await http.post(
        f"/api/runs/{run.id}/rerun", json={"stage": "WBS", "feedback": "smaller tasks"}
    )
    assert r.status_code == 200
    run = await settle(run.id)
    last = run.approvals[-1]
    assert last.decision == ApprovalDecision.CHANGES_REQUESTED and last.feedback == "smaller tasks"
    assert sorted(a.version for a in run.artifacts if a.name == "WBS") == [1, 2]

    for stage in ("WBS", "DESIGN", "PROTOTYPE"):
        r = await http.post(f"/api/runs/{run.id}/approve", json={"stage": stage})
        assert r.status_code == 200, r.text
        assert (
            await http.post(f"/api/runs/{run.id}/approve", json={"stage": stage})
        ).status_code == 409
        run = await settle(run.id)

    assert run.status == "COMPLETE"
    approved = [a for a in run.approvals if a.decision == ApprovalDecision.APPROVED]
    assert len(approved) == 3 and all(a.decided_by == "dashboard" for a in approved)
    texts = [p.get("text", "") for p in fake.posts]
    announced = [t for t in texts if "approved by" in t and "on the dashboard" in t]
    assert len(announced) == 3  # each dashboard decision is posted in Slack
    detail = (await http.get(f"/api/runs/{run.id}")).json()
    assert detail["status"] == "COMPLETE"
    assert len((await http.get(f"/api/runs/{run.id}/activity")).json()) > 0
