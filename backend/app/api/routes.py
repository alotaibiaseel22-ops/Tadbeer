"""REST API consumed by the dashboard.

The dashboard is read-only over pipeline state, except for reviewing outputs
(approving a stage or requesting changes to it), re-running a stage, and asking
for an immediate ClickUp monitoring check. The work breakdown, diagrams and
prototype are approved here, where they can be read in full; the project plan
is approved in Slack (``engine.SLACK_APPROVED``), and every dashboard decision
is announced in the channel so the team still sees it. The requirements are not
gated: they feed the plan directly.

Progress is streamed rather than polled by the browser. The stream itself
re-reads the run once a second, which is the right trade here: runs are minutes
long and low-volume, and a pub/sub broker would be a second service to install
and keep alive for a signal this small.

Every read comes from the in-memory store shared with the Slack listener, which
runs in this same process — that is how Slack-started runs reach the dashboard.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import projects
from app.api.activity import recent_events, run_events
from app.api.auth import decided_by, require_dashboard_auth
from app.config import settings
from app.models import (
    Approval,
    ApprovalDecision,
    Artifact,
    ArtifactKind,
    Deviation,
    Run,
    RunStatus,
    ScheduleProposal,
    Stage,
    StageKind,
    StageStatus,
)
from app.orchestrator import engine, schedule
from app.orchestrator.stages.monitor import check_run
from app.store import store

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["runs"], dependencies=[Depends(require_dashboard_auth)])

#: How often the event stream re-reads the run. A stage takes tens of seconds,
#: so this is far finer-grained than the thing it is watching.
POLL_SECONDS = 1.0
#: Comment frames keep proxies from closing an idle stream.
HEARTBEAT_SECONDS = 15.0

TERMINAL_RUN_STATUSES = {RunStatus.COMPLETE, RunStatus.FAILED, RunStatus.CANCELLED}


class StageOut(BaseModel):
    id: uuid.UUID
    kind: str
    position: int
    status: str
    attempt: int
    error: str | None
    summary: str | None
    started_at: str | None
    completed_at: str | None
    duration_seconds: float | None
    input_tokens: int
    output_tokens: int


class ApprovalOut(BaseModel):
    id: uuid.UUID
    #: The stage the decision was on (INGEST, PLAN, ...), or None if unknown.
    stage: str | None
    decision: str
    feedback: str | None
    decided_by: str | None
    created_at: str


class TeamMemberOut(BaseModel):
    name: str
    role: str
    messages: int


class EventOut(BaseModel):
    id: str
    kind: str
    title: str
    detail: str | None
    status: str
    at: str | None
    run_id: str
    run_title: str


class IntegrationOut(BaseModel):
    name: str
    configured: bool
    detail: str
    url: str | None = None


class AgentSettingOut(BaseModel):
    label: str
    description: str
    enabled: bool
    env: str


class IntegrationsOut(BaseModel):
    integrations: list[IntegrationOut]
    agent: list[AgentSettingOut]
    #: Whether the bot narrates progress in Slack, or only posts the plan card.
    slack_progress_updates: bool


class ArtifactOut(BaseModel):
    id: uuid.UUID
    kind: str
    name: str
    version: int
    data: dict | None
    text: str | None
    created_at: str


class AuditOut(BaseModel):
    id: uuid.UUID
    kind: str
    target: str
    ok: bool
    duration_ms: int
    input_tokens: int
    output_tokens: int
    detail: dict | None
    error: str | None
    created_at: str


class DeviationOut(BaseModel):
    id: uuid.UUID
    kind: str
    severity: str
    task_id: str
    task_name: str
    message: str
    planned_due: str | None
    actual_due: str | None
    detected_at: str
    resolved_at: str | None


class ScheduleChangeOut(BaseModel):
    task_id: str
    task_name: str
    current_due: str | None
    new_due: str
    reason: str


class ScheduleProposalOut(BaseModel):
    id: uuid.UUID
    status: str
    summary: str
    trigger: str
    feedback: str | None
    rejection_feedback: str | None
    decided_by: str | None
    decided_at: str | None
    error: str | None
    created_at: str
    changes: list[ScheduleChangeOut]


class RunSummaryOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    current_stage: str | None
    created_at: str
    clickup_url: str | None
    github_repo_url: str | None
    vercel_url: str | None
    open_deviations: int
    slack_channel_id: str | None
    #: The plan's executive summary, else the requirements' goal.
    description: str | None
    #: Share of stages finished, 0-100.
    progress: int
    diagram_count: int
    requirement_count: int
    approved_count: int
    updated_at: str
    #: The project (projects.json) the run belongs to, if its channel is linked to one.
    project_id: str | None = None
    project_name: str | None = None


class RunDetailOut(RunSummaryOut):
    error: str | None
    started_by: str | None
    slack_thread_ts: str | None
    last_monitored_at: str | None
    monitor_error: str | None
    deviations: list[DeviationOut]
    #: Newest first.
    schedule_proposals: list[ScheduleProposalOut]
    #: True while the Schedule Recovery agent is working on a proposal.
    schedule_busy: bool
    schedule_error: str | None
    stages: list[StageOut]
    artifacts: list[ArtifactOut]
    approvals: list[ApprovalOut]
    team: list[TeamMemberOut]


class RerunIn(BaseModel):
    stage: StageKind
    feedback: str | None = None


class ApproveIn(BaseModel):
    stage: StageKind


def _latest_data(run: Run, kind: ArtifactKind) -> dict:
    matching = [a for a in run.artifacts if a.kind == kind and a.data]
    return max(matching, key=lambda a: a.version).data if matching else {}


def _project_names() -> dict[str, str]:
    try:
        return {p.id: p.name for p in projects.load_projects()}
    except projects.ProjectsFileError:
        log.exception("could not read projects.json")
        return {}


def _summary(run: Run, project_names: dict[str, str] | None = None) -> RunSummaryOut:
    if project_names is None:
        project_names = _project_names() if run.project_id else {}
    finished = {StageStatus.COMPLETE, StageStatus.AWAITING_APPROVAL, StageStatus.SKIPPED}
    done = sum(1 for s in run.stages if s.status in finished)
    stamps = [run.created_at] + [
        t for s in run.stages for t in (s.started_at, s.completed_at) if t is not None
    ]
    description = _latest_data(run, ArtifactKind.PLAN).get("executive_summary") or _latest_data(
        run, ArtifactKind.REQUIREMENTS
    ).get("goal")
    return RunSummaryOut(
        id=run.id,
        title=run.title,
        status=run.status.value,
        current_stage=run.current_stage.value if run.current_stage else None,
        created_at=run.created_at.isoformat(),
        clickup_url=run.clickup_url,
        github_repo_url=run.github_repo_url,
        vercel_url=run.vercel_url,
        open_deviations=sum(1 for d in run.deviations if d.resolved_at is None),
        slack_channel_id=run.slack_channel_id,
        description=description,
        progress=round(100 * done / len(run.stages)) if run.stages else 0,
        diagram_count=len({a.name for a in run.artifacts if a.kind == ArtifactKind.DIAGRAM}),
        requirement_count=len(_latest_data(run, ArtifactKind.REQUIREMENTS).get("features") or []),
        approved_count=sum(1 for a in run.approvals if a.decision == ApprovalDecision.APPROVED),
        updated_at=max(stamps).isoformat(),
        project_id=run.project_id,
        project_name=project_names.get(run.project_id) if run.project_id else None,
    )


def _team(run: Run) -> list[TeamMemberOut]:
    """People in the run's Slack conversation, plus whoever started or approved it."""
    members: dict[str, TeamMemberOut] = {}
    for message in store.conversation_for(run):
        if message.is_bot or not message.user_name:
            continue
        member = members.setdefault(
            message.user_name,
            TeamMemberOut(name=message.user_name, role="Stakeholder", messages=0),
        )
        member.messages += 1
    approvers = {a.decided_by for a in run.approvals if a.decided_by}
    for name in approvers | ({run.started_by} if run.started_by else set()):
        member = members.setdefault(name, TeamMemberOut(name=name, role="", messages=0))
        roles = ["Project Manager"] if name == run.started_by else []
        roles += ["Approver"] if name in approvers else []
        member.role = " · ".join(roles) or member.role
    return sorted(members.values(), key=lambda m: (-m.messages, m.name))


def _event_out(event) -> EventOut:
    return EventOut(
        id=event.id,
        kind=event.kind,
        title=event.title,
        detail=event.detail,
        status=event.status,
        at=_iso(event.at),
        run_id=event.run_id,
        run_title=event.run_title,
    )


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _deviation_out(deviation: Deviation) -> DeviationOut:
    return DeviationOut(
        id=deviation.id,
        kind=deviation.kind.value,
        severity=deviation.severity,
        task_id=deviation.task_id,
        task_name=deviation.task_name,
        message=deviation.message,
        planned_due=_iso(deviation.planned_due),
        actual_due=_iso(deviation.actual_due),
        detected_at=deviation.detected_at.isoformat(),
        resolved_at=_iso(deviation.resolved_at),
    )


def _proposal_out(proposal: ScheduleProposal) -> ScheduleProposalOut:
    return ScheduleProposalOut(
        id=proposal.id,
        status=proposal.status.value,
        summary=proposal.summary,
        trigger=proposal.trigger,
        feedback=proposal.feedback,
        rejection_feedback=proposal.rejection_feedback,
        decided_by=proposal.decided_by,
        decided_at=_iso(proposal.decided_at),
        error=proposal.error,
        created_at=proposal.created_at.isoformat(),
        changes=[
            ScheduleChangeOut(
                task_id=c.task_id,
                task_name=c.task_name,
                current_due=_iso(c.current_due),
                new_due=c.new_due.isoformat(),
                reason=c.reason,
            )
            for c in proposal.changes
        ],
    )


def _stage_out(stage: Stage) -> StageOut:
    return StageOut(
        id=stage.id,
        kind=stage.kind.value,
        position=stage.position,
        status=stage.status.value,
        attempt=stage.attempt,
        error=stage.error,
        summary=stage.summary,
        started_at=_iso(stage.started_at),
        completed_at=_iso(stage.completed_at),
        duration_seconds=stage.duration_seconds,
        input_tokens=stage.input_tokens,
        output_tokens=stage.output_tokens,
    )


def _artifact_out(artifact: Artifact) -> ArtifactOut:
    return ArtifactOut(
        id=artifact.id,
        kind=artifact.kind.value,
        name=artifact.name,
        version=artifact.version,
        data=artifact.data,
        text=artifact.text,
        created_at=artifact.created_at.isoformat(),
    )


def _detail(run: Run) -> RunDetailOut:
    return RunDetailOut(
        **_summary(run).model_dump(),
        error=run.error,
        started_by=run.started_by,
        slack_thread_ts=run.slack_thread_ts,
        last_monitored_at=_iso(run.last_monitored_at),
        monitor_error=run.monitor_error,
        deviations=[
            _deviation_out(d)
            for d in sorted(run.deviations, key=lambda d: d.detected_at, reverse=True)
        ],
        schedule_proposals=[
            _proposal_out(p)
            for p in sorted(run.schedule_proposals, key=lambda p: p.created_at, reverse=True)
        ],
        schedule_busy=schedule.busy(run),
        schedule_error=run.schedule_error,
        stages=[_stage_out(s) for s in sorted(run.stages, key=lambda s: s.position)],
        artifacts=[
            _artifact_out(a)
            for a in sorted(run.artifacts, key=lambda a: (a.kind.value, a.name, a.version))
        ],
        approvals=[
            ApprovalOut(
                id=a.id,
                stage=next((s.kind.value for s in run.stages if s.id == a.stage_id), None),
                decision=a.decision.value,
                feedback=a.feedback,
                decided_by=a.decided_by,
                created_at=a.created_at.isoformat(),
            )
            for a in run.approvals
        ],
        team=_team(run),
    )


def _load(run_id: uuid.UUID) -> Run:
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@router.get("/runs", response_model=list[RunSummaryOut])
async def list_runs(project_id: str | None = None) -> list[RunSummaryOut]:
    """Newest first; ``?project_id=`` narrows to one project's runs."""
    names = _project_names()
    runs = store.list_runs()
    if project_id:
        runs = [run for run in runs if run.project_id == project_id]
    return [_summary(run, names) for run in runs[:100]]


@router.get("/runs/{run_id}", response_model=RunDetailOut)
async def get_run(run_id: uuid.UUID) -> RunDetailOut:
    return _detail(_load(run_id))


class WbsTaskOut(BaseModel):
    wbs_id: str | None
    clickup_id: str | None
    url: str | None
    name: str
    planned_name: str | None
    description: str
    phase: str
    status: str | None
    status_type: str | None
    status_color: str | None
    assignees: list[str]
    due: str | None
    planned_due: str | None
    estimate_days: int | None
    owner_role: str | None
    depends_on: list[str]
    #: Open deviation kinds for this task (renamed, edited, overdue...).
    changes: list[str]
    removed: bool


class WbsOut(BaseModel):
    published: bool
    clickup_url: str | None
    synced_at: str | None
    error: str | None
    total: int
    done: int
    in_progress: int
    progress: int
    changed: int
    tasks: list[WbsTaskOut]
    #: Tasks created in ClickUp that the plan never had.
    added: list[WbsTaskOut]


def _ms_iso(value) -> str | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, UTC).isoformat()
    except (TypeError, ValueError):
        return None


@router.get("/runs/{run_id}/wbs", response_model=WbsOut)
async def get_wbs(run_id: uuid.UUID) -> WbsOut:
    """The work breakdown as planned, merged with ClickUp as of the latest sync."""
    run = _load(run_id)
    data = _latest_data(run, ArtifactKind.WBS)
    planned = data.get("tasks") or []
    names = {t["id"]: t["name"] for t in planned}
    open_changes: dict[str, list[str]] = {}
    for deviation in run.deviations:
        if deviation.resolved_at is None:
            open_changes.setdefault(deviation.task_id, []).append(deviation.kind.value)

    tasks = []
    for item in planned:
        entry = run.clickup_tasks.get(item["id"]) or {}
        live = run.clickup_snapshot.get(entry.get("id", "")) if entry else None
        removed = bool(run.clickup_snapshot) and bool(entry) and live is None
        tasks.append(
            WbsTaskOut(
                wbs_id=item["id"],
                clickup_id=entry.get("id"),
                url=(live or {}).get("url"),
                name=(live or {}).get("name") or item["name"],
                planned_name=item["name"],
                description=(live or {}).get("description") or item.get("description", ""),
                phase=item.get("phase") or "",
                status=(live or {}).get("status"),
                status_type=(live or {}).get("status_type"),
                status_color=(live or {}).get("status_color"),
                assignees=[a for a in (live or {}).get("assignees", []) if a],
                due=_ms_iso((live or {}).get("due")),
                planned_due=_ms_iso(entry.get("planned_due")),
                estimate_days=item.get("estimate_days"),
                owner_role=item.get("owner_role"),
                depends_on=[names.get(d, d) for d in item.get("depends_on", [])],
                changes=open_changes.get(item["id"], []),
                removed=removed,
            )
        )

    planned_ids = {e.get("id") for e in run.clickup_tasks.values()}
    added = [
        WbsTaskOut(
            wbs_id=None,
            clickup_id=task_id,
            url=live.get("url"),
            name=live.get("name") or "Untitled task",
            planned_name=None,
            description=live.get("description") or "",
            phase=live.get("list") or "",
            status=live.get("status"),
            status_type=live.get("status_type"),
            status_color=live.get("status_color"),
            assignees=[a for a in live.get("assignees", []) if a],
            due=_ms_iso(live.get("due")),
            planned_due=None,
            estimate_days=None,
            owner_role=None,
            depends_on=[],
            changes=["TASK_ADDED"],
            removed=False,
        )
        for task_id, live in run.clickup_snapshot.items()
        if task_id not in planned_ids
    ]

    current = [t for t in tasks if not t.removed] + added
    done = sum(1 for t in current if t.status_type in ("done", "closed"))
    in_progress = sum(
        1 for t in current if t.status_type and t.status_type not in ("done", "closed", "open")
    )
    edits = {"TASK_RENAMED", "DESCRIPTION_CHANGED", "TASK_ADDED", "TASK_REMOVED", "DUE_DATE_MOVED"}
    return WbsOut(
        published=bool(run.clickup_folder_id or run.clickup_list_id),
        clickup_url=run.clickup_url,
        synced_at=_iso(run.last_monitored_at),
        error=run.monitor_error,
        total=len(current),
        done=done,
        in_progress=in_progress,
        progress=round(100 * done / len(current)) if current else 0,
        changed=sum(1 for t in tasks + added if set(t.changes) & edits),
        tasks=tasks,
        added=added,
    )


@router.get("/runs/{run_id}/activity", response_model=list[EventOut])
async def get_activity(run_id: uuid.UUID) -> list[EventOut]:
    """The run's history, oldest first, then the stages still to come."""
    return [_event_out(e) for e in run_events(_load(run_id))]


@router.get("/activity", response_model=list[EventOut])
async def recent_activity(limit: int = 8) -> list[EventOut]:
    """The newest events across every run, for the dashboard."""
    return [_event_out(e) for e in recent_events(store.list_runs(limit=50), limit)]


class AlertOut(DeviationOut):
    run_id: uuid.UUID
    run_title: str
    project_name: str | None


#: Most urgent first.
_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


@router.get("/alerts", response_model=list[AlertOut])
async def list_alerts() -> list[AlertOut]:
    """Open overdue, at-risk, blocked and deleted tasks across every run, for the alert bar.

    These are the problems the monitor alerts on (see app.orchestrator.schedule);
    renames and edits made in ClickUp are left to each project's own page.
    """
    names = _project_names()
    alerts = [
        AlertOut(
            **_deviation_out(d).model_dump(),
            run_id=run.id,
            run_title=run.title,
            project_name=names.get(run.project_id) if run.project_id else None,
        )
        for run in store.list_runs()
        for d in run.deviations
        if d.resolved_at is None and d.kind in schedule.ALERT_KINDS
    ]
    alerts.sort(key=lambda a: (_SEVERITY_ORDER.get(a.severity, 3), a.detected_at))
    return alerts


@router.get("/integrations", response_model=IntegrationsOut)
async def integrations() -> IntegrationsOut:
    """Which services are configured, and how the agent is set up.

    Configured means the credentials are present in .env, not that they were
    checked just now; `make check` does the live verification. Nothing secret
    is returned.
    """
    slack_mode = "HTTP" if settings.slack_mode.strip().lower() == "http" else "Socket Mode"
    slack_ready = bool(
        settings.slack_bot_token
        and (settings.slack_signing_secret if slack_mode == "HTTP" else settings.slack_app_token)
    )
    # Imported here: the Slack module builds the bot app at import time.
    from app.integrations.slack import workspace_url

    slack_url = await workspace_url()
    owner = settings.github_owner
    design_model = settings.llm_design_model or settings.llm_model
    return IntegrationsOut(
        slack_progress_updates=settings.slack_progress_updates,
        integrations=[
            IntegrationOut(
                name="Slack",
                configured=slack_ready,
                detail=f"Conversation capture and approvals · {slack_mode}",
                url=slack_url,
            ),
            IntegrationOut(
                name="ClickUp",
                configured=bool(settings.clickup_api_token and settings.clickup_space_id),
                detail=f"Work breakdown · Space {settings.clickup_space_id or 'not set'}",
                url="https://app.clickup.com",
            ),
            IntegrationOut(
                name="GitHub",
                configured=bool(settings.github_token),
                detail=f"Prototype repositories · {owner or 'owner not set'}",
                url=f"https://github.com/{owner}" if owner else "https://github.com",
            ),
            IntegrationOut(
                name="Vercel",
                configured=bool(settings.vercel_token),
                detail="Live prototype deployments",
                url="https://vercel.com/dashboard",
            ),
            IntegrationOut(
                name="OpenAI",
                configured=bool(settings.openai_api_key),
                detail=f"{settings.llm_model} · design: {design_model}",
                url="https://platform.openai.com/usage",
            ),
        ],
        agent=[
            AgentSettingOut(
                label="Slack Monitoring",
                description="Capture project discussions in channels the bot is in",
                enabled=slack_ready,
                env="SLACK_BOT_TOKEN",
            ),
            AgentSettingOut(
                label="Require Approval",
                description=(
                    "The plan is approved in Slack; the work breakdown, diagrams and "
                    "prototype on the dashboard. The requirements go straight into the plan"
                ),
                enabled=True,
                env="always on",
            ),
            AgentSettingOut(
                label="Publish to ClickUp",
                description="Push the approved work breakdown into ClickUp",
                enabled=settings.clickup_enabled,
                env="CLICKUP_ENABLED",
            ),
            AgentSettingOut(
                label="Monitor ClickUp",
                description=(
                    f"Check published projects against the plan every "
                    f"{settings.monitor_interval_seconds // 60 or 1} min"
                ),
                enabled=settings.monitor_enabled and settings.clickup_enabled,
                env="MONITOR_ENABLED",
            ),
        ],
    )


@router.post("/runs/{run_id}/monitor", response_model=RunDetailOut)
async def monitor_now(run_id: uuid.UUID) -> RunDetailOut:
    """Check the run's ClickUp project now, rather than waiting for the loop."""
    run = _load(run_id)
    if not await check_run(run):
        raise HTTPException(status_code=400, detail="This run has not been published to ClickUp")
    return _detail(run)


@router.post("/runs/{run_id}/schedule", response_model=RunDetailOut)
async def propose_schedule(run_id: uuid.UUID) -> RunDetailOut:
    """Ask the Schedule Recovery agent for a revised schedule, posted in Slack to approve.

    Approval stays in Slack, like the plan's. Returns at once; the proposal
    appears on the run when the agent has finished.
    """
    run = _load(run_id)
    if not run.clickup_tasks:
        raise HTTPException(status_code=400, detail="This run has not been published to ClickUp")
    if schedule.busy(run):
        raise HTTPException(status_code=409, detail="A revised schedule is already being prepared.")
    if schedule.pending_proposal(run) is not None:
        raise HTTPException(
            status_code=409,
            detail="A revised schedule is already waiting for approval in Slack.",
        )
    if not run.clickup_snapshot:
        # The agent works from the latest ClickUp check; make sure there is one.
        await check_run(run)
    run.schedule_error = None
    schedule.start_proposal(run, trigger="dashboard")
    return _detail(run)


@router.get("/runs/{run_id}/audit", response_model=list[AuditOut])
async def get_audit(run_id: uuid.UUID) -> list[AuditOut]:
    """Every model and external API call this run made."""
    return [
        AuditOut(
            id=row.id,
            kind=row.kind,
            target=row.target,
            ok=row.ok,
            duration_ms=row.duration_ms,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            detail=row.detail,
            error=row.error,
            created_at=row.created_at.isoformat(),
        )
        for row in store.audit_for(run_id)
    ]


@router.get("/runs/{run_id}/artifacts/{artifact_id}", response_model=ArtifactOut)
async def get_artifact(run_id: uuid.UUID, artifact_id: uuid.UUID) -> ArtifactOut:
    run = store.get_run(run_id)
    artifacts = run.artifacts if run is not None else []
    artifact = next((a for a in artifacts if a.id == artifact_id), None)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return _artifact_out(artifact)


@router.get("/stages/{stage_id}", response_model=StageOut)
async def get_stage(stage_id: uuid.UUID) -> StageOut:
    stage = store.get_stage(stage_id)
    if stage is None:
        raise HTTPException(status_code=404, detail="Stage not found")
    return _stage_out(stage)


@router.post("/runs/{run_id}/approve", response_model=RunDetailOut)
async def approve(
    run_id: uuid.UUID, body: ApproveIn, user: str = Depends(decided_by)
) -> RunDetailOut:
    """Approve a stage waiting on the dashboard, then run the next one in the background."""
    run = _load(run_id)
    target = next((stage for stage in run.stages if stage.kind == body.stage), None)
    if target is None:
        raise HTTPException(status_code=400, detail=f"{body.stage} is not a stage of this run")
    if body.stage in engine.SLACK_APPROVED:
        raise HTTPException(
            status_code=409, detail="The project plan is approved in the project's Slack channel."
        )
    if target.status != StageStatus.AWAITING_APPROVAL:
        raise HTTPException(
            status_code=409,
            detail="This was already decided, or the project has moved on since.",
        )

    await engine.mark_stage_approved(run_id, body.stage)
    run.approvals.append(
        Approval(
            run_id=run.id,
            stage_id=target.id,
            decision=ApprovalDecision.APPROVED,
            decided_by=user,
        )
    )
    # Claimed now, so a second click, or a re-run, is refused until the next
    # stage settles.
    run.status = RunStatus.PENDING
    asyncio.create_task(_continue_in_background(run_id, body.stage, user))
    return _detail(run)


async def _continue_in_background(run_id: uuid.UUID, stage: StageKind, user: str) -> None:
    """Detached from the request, which has already been answered."""
    # Imported here: the Slack module builds the bot app at import time.
    from app.integrations.slack import continue_after_dashboard_approval

    try:
        await continue_after_dashboard_approval(run_id, stage, user)
    except Exception:  # noqa: BLE001 - a background task must not die silently
        log.exception("continuing run %s after %s was approved failed", run_id, stage)


@router.post("/runs/{run_id}/rerun", response_model=RunDetailOut)
async def rerun(run_id: uuid.UUID, body: RerunIn, user: str = Depends(decided_by)) -> RunDetailOut:
    """Reset a stage and everything after it, then run forward in the background.

    Returns immediately with the reset state. A run takes minutes; holding the
    HTTP request open for it would only invite a proxy to time it out. Feedback
    on an output is recorded as a change request, like one made in Slack.
    """
    run = _load(run_id)
    target = next((stage for stage in run.stages if stage.kind == body.stage), None)
    if target is None:
        raise HTTPException(status_code=400, detail=f"{body.stage} is not a stage of this run")
    if body.stage in engine.SLACK_APPROVED and target.status == StageStatus.AWAITING_APPROVAL:
        raise HTTPException(
            status_code=409,
            detail="The project plan is waiting for a decision in Slack. "
            "Approve it or request changes on its card there.",
        )
    # Two runs of the same pipeline at once would overwrite each other's work.
    if run.status in (RunStatus.PENDING, RunStatus.RUNNING):
        raise HTTPException(
            status_code=409,
            detail="The agents are already working on this project. Wait until they finish.",
        )
    if run.status == RunStatus.CANCELLED:
        raise HTTPException(status_code=409, detail="This project was cancelled.")
    if target.status not in (
        StageStatus.COMPLETE,
        StageStatus.FAILED,
        StageStatus.AWAITING_APPROVAL,
    ):
        raise HTTPException(
            status_code=409,
            detail=f"{body.stage} has not been produced yet, so it cannot be revised.",
        )

    feedback = (body.feedback or "").strip() or None
    if feedback:
        run.approvals.append(
            Approval(
                run_id=run.id,
                stage_id=target.id,
                decision=ApprovalDecision.CHANGES_REQUESTED,
                feedback=feedback,
                decided_by=user,
            )
        )
    # Claimed now, before the background task starts, so a second click is refused.
    run.status = RunStatus.PENDING
    run.error = None
    asyncio.create_task(_rerun_in_background(run_id, body.stage, feedback))
    return _detail(run)


async def _rerun_in_background(run_id: uuid.UUID, stage: StageKind, feedback: str | None) -> None:
    """Detached from the request, which has already been answered."""
    # Imported here: the Slack module builds the bot app at import time.
    from app.integrations.slack import rerun_with_slack

    try:
        await rerun_with_slack(run_id, stage, feedback)
    except Exception:  # noqa: BLE001 - a background task must not die silently
        log.exception("background re-run of %s on run %s failed", stage, run_id)


def _signature(run: Run) -> tuple:
    """What has to change for the dashboard to need a new frame."""
    return (
        run.status,
        run.current_stage,
        run.error,
        run.clickup_url,
        run.github_repo_url,
        run.vercel_url,
        len(run.artifacts),
        run.last_monitored_at,
        run.monitor_error,
        len(run.deviations),
        sum(1 for d in run.deviations if d.resolved_at is None),
        tuple((p.id, p.status) for p in run.schedule_proposals),
        schedule.busy(run),
        run.schedule_error,
        tuple(sorted((s.kind, s.status, s.attempt, s.error) for s in run.stages)),
    )


@router.get("/runs/{run_id}/events")
async def stream_events(run_id: uuid.UUID) -> StreamingResponse:
    """Server-sent events: one frame per actual change, then done."""

    async def frames() -> AsyncIterator[str]:
        previous: tuple | None = None
        since_heartbeat = 0.0
        try:
            while True:
                run = _load(run_id)
                signature = _signature(run)
                if signature != previous:
                    previous = signature
                    since_heartbeat = 0.0
                    payload = _detail(run).model_dump(mode="json")
                    yield f"data: {json.dumps(payload)}\n\n"
                if run.status in TERMINAL_RUN_STATUSES:
                    yield "event: end\ndata: {}\n\n"
                    return

                await asyncio.sleep(POLL_SECONDS)
                since_heartbeat += POLL_SECONDS
                if since_heartbeat >= HEARTBEAT_SECONDS:
                    since_heartbeat = 0.0
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:  # the browser navigated away
            raise
        except HTTPException:
            yield 'event: error\ndata: {"detail": "Run not found"}\n\n'

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # Nginx and friends buffer streamed responses into uselessness.
            "X-Accel-Buffering": "no",
        },
    )
