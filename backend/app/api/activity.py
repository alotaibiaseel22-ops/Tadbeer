"""A run's history as dated events, for the dashboard's timeline and activity feed.

Everything here is derived from state the pipeline already records — stage
timestamps, approvals, deviations — so the timeline cannot drift from what
actually happened.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.models import (
    ApprovalDecision,
    DeviationKind,
    ProposalStatus,
    Run,
    StageKind,
    StageStatus,
)
from app.orchestrator.engine import SLACK_APPROVED

#: What each stage's completion means, in the words of the timeline.
DONE_TITLE = {
    StageKind.INGEST: "Requirements extracted",
    StageKind.PLAN: "Project plan drafted",
    StageKind.WBS: "Work breakdown published",
    StageKind.DESIGN: "System design generated",
    StageKind.PROTOTYPE: "Prototype deployed",
    StageKind.DONE: "Project delivered",
}

RUNNING_TITLE = {
    StageKind.INGEST: "Extracting requirements",
    StageKind.PLAN: "Drafting the project plan",
    StageKind.WBS: "Building the work breakdown",
    StageKind.DESIGN: "Drawing the system design",
    StageKind.PROTOTYPE: "Building the prototype",
    StageKind.DONE: "Wrapping up",
}

UPCOMING_TITLE = {
    StageKind.INGEST: "Requirements extraction",
    StageKind.PLAN: "Project plan",
    StageKind.WBS: "Work breakdown in ClickUp",
    StageKind.DESIGN: "System design diagrams",
    StageKind.PROTOTYPE: "Prototype on GitHub and Vercel",
    StageKind.DONE: "Delivery summary",
}


#: What an approval was for, by the stage it was given on.
APPROVAL_SUBJECT = {
    StageKind.INGEST: "Requirements",
    StageKind.PLAN: "Plan",
    StageKind.WBS: "Work breakdown",
    StageKind.DESIGN: "Diagrams",
    StageKind.PROTOTYPE: "Prototype",
}


CHANGE_TITLE = {
    DeviationKind.OVERDUE: "Overdue in ClickUp",
    DeviationKind.DUE_SOON: "At risk in ClickUp",
    DeviationKind.DUE_DATE_MOVED: "Due date moved in ClickUp",
    DeviationKind.DEPENDENCY_LATE: "Blocked in ClickUp",
    DeviationKind.TASK_REMOVED: "Task deleted in ClickUp",
    DeviationKind.TASK_RENAMED: "Task renamed in ClickUp",
    DeviationKind.DESCRIPTION_CHANGED: "Task edited in ClickUp",
    DeviationKind.TASK_ADDED: "Task added in ClickUp",
}


@dataclass
class Event:
    """One row of the timeline. ``id`` is stable across polls so React can key on it."""

    id: str
    kind: str
    title: str
    detail: str | None
    #: completed | in_progress | pending | upcoming | failed | warning
    status: str
    at: datetime | None
    run_id: str
    run_title: str


def run_events(run: Run, *, include_upcoming: bool = True) -> list[Event]:
    """Every event in ``run``, oldest first; upcoming stages last, undated."""
    rid, title = str(run.id), run.title

    def event(key, kind, name, detail, status, at):
        return Event(f"{rid}:{key}", kind, name, detail, status, at, rid, title)

    events = [
        event(
            "created",
            "run",
            "Project created",
            f"Started from Slack by {run.started_by}" if run.started_by else "Started from Slack",
            "completed",
            run.created_at,
        )
    ]

    for stage in sorted(run.stages, key=lambda s: s.position):
        key = f"stage:{stage.kind.value}"
        if stage.status == StageStatus.COMPLETE:
            events.append(
                event(
                    key,
                    stage.kind.value,
                    DONE_TITLE[stage.kind],
                    stage.summary,
                    "completed",
                    stage.completed_at,
                )
            )
        elif stage.status == StageStatus.AWAITING_APPROVAL:
            events.append(
                event(
                    key,
                    stage.kind.value,
                    f"{DONE_TITLE[stage.kind]}, awaiting approval",
                    "Approve or request changes in Slack"
                    if stage.kind in SLACK_APPROVED
                    else "Approve or request changes on the dashboard",
                    "pending",
                    stage.completed_at,
                )
            )
        elif stage.status == StageStatus.RUNNING:
            events.append(
                event(
                    key,
                    stage.kind.value,
                    RUNNING_TITLE[stage.kind],
                    None,
                    "in_progress",
                    stage.started_at,
                )
            )
        elif stage.status == StageStatus.FAILED:
            events.append(
                event(
                    key,
                    stage.kind.value,
                    f"Stopped at {UPCOMING_TITLE[stage.kind].lower()}",
                    stage.error,
                    "failed",
                    stage.completed_at,
                )
            )

    stage_kinds = {stage.id: stage.kind for stage in run.stages}
    for approval in run.approvals:
        approved = approval.decision == ApprovalDecision.APPROVED
        subject = APPROVAL_SUBJECT.get(stage_kinds.get(approval.stage_id), "Output")
        events.append(
            event(
                f"approval:{approval.id}",
                "approval",
                f"{subject} {'approved' if approved else 'changes requested'}"
                + (f" by {approval.decided_by}" if approval.decided_by else ""),
                None if approved else approval.feedback,
                "completed" if approved else "warning",
                approval.created_at,
            )
        )

    for deviation in run.deviations:
        label = CHANGE_TITLE.get(deviation.kind, "ClickUp")
        events.append(
            event(
                f"deviation:{deviation.id}",
                "deviation",
                f"{label}: {deviation.task_name}",
                deviation.message,
                "completed" if deviation.resolved_at else "warning",
                deviation.detected_at,
            )
        )

    for proposal in run.schedule_proposals:
        moved = f"{len(proposal.changes)} due date(s)"
        events.append(
            event(
                f"schedule:{proposal.id}",
                "schedule",
                f"Revised schedule proposed ({moved})",
                proposal.summary,
                "pending" if proposal.status == ProposalStatus.PENDING else "completed",
                proposal.created_at,
            )
        )
        if proposal.decided_at is None:
            continue
        outcome = {
            ProposalStatus.APPROVED: (f"Revised schedule approved; {moved} moved", "completed"),
            ProposalStatus.FAILED: ("Revised schedule approved; ClickUp refused some", "failed"),
            ProposalStatus.REJECTED: (
                "Revised schedule sent back"
                if proposal.rejection_feedback
                else "Revised schedule dismissed",
                "warning",
            ),
        }.get(proposal.status)
        if outcome:
            title, status = outcome
            events.append(
                event(
                    f"schedule-decision:{proposal.id}",
                    "schedule",
                    title + (f" by {proposal.decided_by}" if proposal.decided_by else ""),
                    proposal.rejection_feedback or proposal.error,
                    status,
                    proposal.decided_at,
                )
            )

    # Approvals, deviations and proposals were appended after the stages, so
    # sort everything by time to interleave them in the order they happened.
    dated = sorted((e for e in events if e.at), key=lambda e: e.at)
    if not include_upcoming:
        return dated
    upcoming = [
        event(
            f"upcoming:{stage.kind.value}",
            stage.kind.value,
            UPCOMING_TITLE[stage.kind],
            None,
            "upcoming",
            None,
        )
        for stage in sorted(run.stages, key=lambda s: s.position)
        if stage.status in (StageStatus.PENDING, StageStatus.SKIPPED)
    ]
    return dated + upcoming


def recent_events(runs: list[Run], limit: int) -> list[Event]:
    """The newest dated events across ``runs``."""
    events = [e for run in runs for e in run_events(run, include_upcoming=False)]
    return sorted(events, key=lambda e: e.at, reverse=True)[:limit]
