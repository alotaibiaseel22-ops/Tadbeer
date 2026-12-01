"""Unit tests: pipeline order, approval gates and versioning (FR-5.1, FR-5.3, FR-5.5)."""

import pytest

from app.models import ArtifactKind, StageKind, StageStatus
from app.orchestrator import engine
from app.orchestrator.base import ProducedArtifact, StageResult


class FakeStage:
    def __init__(self, kind):
        self.kind = kind
        self.feedback = []

    async def run(self, ctx):
        self.feedback.append(ctx.feedback)
        return StageResult(
            artifacts=[ProducedArtifact(kind=ArtifactKind.SUMMARY, name=self.kind.value, data={})],
            summary=f"{self.kind} done",
        )


@pytest.fixture
def fake_stages(monkeypatch):
    stages = {kind: FakeStage(kind) for kind in engine.REGISTRY}
    monkeypatch.setattr(engine, "REGISTRY", stages)
    return stages


def status(run, kind):
    return next(s for s in run.stages if s.kind == kind).status


def test_gate_configuration():
    assert {
        StageKind.PLAN,
        StageKind.WBS,
        StageKind.DESIGN,
        StageKind.PROTOTYPE,
    } == engine.APPROVAL_GATES
    assert StageKind.INGEST not in engine.APPROVAL_GATES
    assert {StageKind.PLAN} == engine.SLACK_APPROVED
    assert {StageKind.WBS, StageKind.DESIGN, StageKind.PROTOTYPE} == engine.DASHBOARD_APPROVED


async def test_requirements_flow_straight_into_plan_which_waits(fake_stages):
    run = await engine.create_run(title="t")
    await engine.advance(run.id)
    await engine.advance(run.id)
    assert status(run, StageKind.INGEST) == StageStatus.COMPLETE
    assert status(run, StageKind.PLAN) == StageStatus.AWAITING_APPROVAL
    await engine.advance(run.id)  # must not move past the gate
    assert status(run, StageKind.WBS) == StageStatus.PENDING


async def test_each_gate_must_be_approved(fake_stages):
    run = await engine.create_run(title="t")
    for kind in (StageKind.PLAN, StageKind.WBS, StageKind.DESIGN, StageKind.PROTOTYPE):
        while status(run, kind) != StageStatus.AWAITING_APPROVAL:
            await engine.advance(run.id)
        await engine.mark_stage_approved(run.id, kind)
        assert status(run, kind) == StageStatus.COMPLETE
    await engine.advance(run.id)
    assert status(run, StageKind.DONE) == StageStatus.COMPLETE
    assert run.status == "COMPLETE"


async def test_request_changes_adds_a_version_and_resets_later_stages(fake_stages):
    run = await engine.create_run(title="t")
    while status(run, StageKind.PLAN) != StageStatus.AWAITING_APPROVAL:
        await engine.advance(run.id)
    await engine.rerun_stage(run.id, StageKind.PLAN, feedback="add a testing phase")
    while status(run, StageKind.PLAN) != StageStatus.AWAITING_APPROVAL:
        await engine.advance(run.id)
    versions = sorted(a.version for a in run.artifacts if a.name == "PLAN")
    assert versions == [1, 2]
    assert fake_stages[StageKind.PLAN].feedback[-1] == "add a testing phase"
