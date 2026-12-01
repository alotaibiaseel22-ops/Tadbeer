"""Schedule recovery — what happens after the monitor finds a problem.

The monitor (:mod:`app.orchestrator.stages.monitor`) only detects. This module
acts on what it found, in three steps:

1. **Alert.** Newly opened overdue, at-risk, blocked or deleted tasks are posted
   to the project's Slack channel, so the team hears about them without having
   to open the dashboard.
2. **Propose.** When a task has actually slipped (overdue, or blocked by an
   overdue dependency), the Schedule Recovery agent proposes new due dates. Its
   proposal is then checked here, not trusted: dates must be in the future, only
   unfinished tasks may move, and every task must stay after the tasks it
   depends on. The proposal is posted in Slack with Approve / Request changes /
   Dismiss buttons, like the project plan.
3. **Apply.** On approval the new due dates are written to ClickUp and become
   the plan the monitor measures against, so an approved move is not reported
   as a deviation afterwards.

At most one proposal per run is pending at a time. Proposals live in memory
with the run, and are lost on restart like everything else.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, date, datetime, timedelta

from app import audit
from app.config import settings
from app.integrations.clickup import ClickUpClient
from app.llm.crew import SCHEDULE_RECOVERY, run_agent
from app.models import (
    ArtifactKind,
    AuditLog,
    Deviation,
    DeviationKind,
    ProposalStatus,
    Run,
    ScheduleChange,
    ScheduleProposal,
)
from app.orchestrator.base import StageFailed, artifact_data
from app.schemas.schedule import RevisedSchedule
from app.schemas.wbs import WorkBreakdownStructure
from app.store import store

log = logging.getLogger(__name__)

#: Problems worth interrupting the team for. Renames and edits are not.
ALERT_KINDS = {
    DeviationKind.OVERDUE,
    DeviationKind.DUE_SOON,
    DeviationKind.DEPENDENCY_LATE,
    DeviationKind.TASK_REMOVED,
}
#: Problems that mean the schedule itself no longer holds.
SLIP_KINDS = {DeviationKind.OVERDUE, DeviationKind.DEPENDENCY_LATE}
DONE_STATUS_TYPES = {"done", "closed"}

#: Runs a proposal is being generated for right now, so two triggers never race.
_proposing: set[uuid.UUID] = set()
#: Strong references to background tasks, which asyncio would otherwise drop.
_background: set[asyncio.Task] = set()


class ScheduleError(RuntimeError):
    """A revised schedule could not be proposed or applied; the message says why."""


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


def _wbs(run: Run) -> WorkBreakdownStructure | None:
    try:
        return WorkBreakdownStructure.model_validate(artifact_data(run, ArtifactKind.WBS))
    except StageFailed:
        return None


def _from_ms(value: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, UTC)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _midnight(day: date) -> datetime:
    """A due date as ClickUp holds one set without a time: midnight UTC."""
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def pending_proposal(run: Run) -> ScheduleProposal | None:
    return next((p for p in run.schedule_proposals if p.status == ProposalStatus.PENDING), None)


def find_proposal(run: Run, proposal_id: uuid.UUID) -> ScheduleProposal | None:
    return next((p for p in run.schedule_proposals if p.id == proposal_id), None)


# ---------------------------------------------------------------- after a check


def after_check(run: Run, opened: list[Deviation]) -> None:
    """Called by the monitor with the deviations a check newly opened. Never blocks it."""
    if not opened or not run.slack_channel_id:
        return
    alerts = [d for d in opened if d.kind in ALERT_KINDS]
    slipped = any(d.kind in SLIP_KINDS for d in opened)
    if alerts or slipped:
        _spawn(_follow_up(run.id, alerts, slipped))


async def _follow_up(run_id: uuid.UUID, alerts: list[Deviation], slipped: bool) -> None:
    # Imported here: the Slack module builds the bot app at import time.
    from app.integrations import slack

    run = store.get_run(run_id)
    if run is None:
        return
    if alerts and settings.monitor_slack_alerts:
        try:
            await slack.post_deviation_alert(run, alerts)
        except Exception:  # noqa: BLE001 - an alert must never stop the monitor
            log.exception("could not post the monitoring alert for run %s", run_id)
    if slipped and settings.monitor_propose_schedule and pending_proposal(run) is None:
        await propose_and_post(run_id, trigger="monitor")


async def propose_and_post(
    run_id: uuid.UUID, *, trigger: str, feedback: str | None = None
) -> ScheduleProposal | None:
    """Propose a revised schedule and post it in Slack for approval. Never raises."""
    from app.integrations import slack

    run = store.get_run(run_id)
    if run is None:
        return None
    # Someone asked for this one, so they hear back even when nothing comes of it.
    asked = trigger != "monitor"
    try:
        proposal = await propose(run, trigger=trigger, feedback=feedback)
    except ScheduleError as exc:
        run.schedule_error = str(exc)
        log.warning("no revised schedule for run %s: %s", run_id, exc)
        if asked:
            await _note(slack, run, f":warning: No revised schedule: {exc}")
        return None
    except Exception as exc:  # noqa: BLE001 - lands on the run for the dashboard
        run.schedule_error = f"{type(exc).__name__}: {exc}"
        log.exception("proposing a revised schedule for run %s failed", run_id)
        if asked:
            await _note(slack, run, slack.explain_failure(exc))
        return None
    if proposal is None:
        if asked:
            await _note(slack, run, f":white_check_mark: *{run.title}*: no due dates need to move.")
        return None
    try:
        await slack.post_schedule_proposal(run, proposal)
    except Exception as exc:  # noqa: BLE001 - the proposal still shows on the dashboard
        run.schedule_error = f"The proposal was made but could not be posted to Slack: {exc}"
        log.exception("could not post the revised schedule for run %s", run_id)
    return proposal


async def _note(slack, run: Run, text: str) -> None:
    if slack.app is None or not run.slack_channel_id:
        return
    try:
        await slack.post(slack.app.client, run.slack_channel_id, text, run.slack_thread_ts)
    except Exception:  # noqa: BLE001 - a courtesy message
        log.warning("could not post a schedule note for run %s", run.id, exc_info=True)


def start_proposal(run: Run, *, trigger: str, feedback: str | None = None) -> None:
    """Propose in the background; for callers that must answer at once."""
    _spawn(propose_and_post(run.id, trigger=trigger, feedback=feedback))


def busy(run: Run) -> bool:
    return run.id in _proposing


# ---------------------------------------------------------------- propose


async def propose(
    run: Run, *, trigger: str, feedback: str | None = None, today: date | None = None
) -> ScheduleProposal | None:
    """Ask the agent for new due dates, check them, and record a PENDING proposal.

    Returns None if nothing needs to move. Raises :class:`ScheduleError` when a
    proposal cannot be made at all.
    """
    if run.id in _proposing:
        raise ScheduleError("A revised schedule is already being prepared for this project.")
    if pending_proposal(run) is not None:
        raise ScheduleError("A revised schedule is already waiting for approval in Slack.")
    wbs = _wbs(run)
    if wbs is None or not run.clickup_tasks or not run.clickup_snapshot:
        raise ScheduleError(
            "This project has no ClickUp tasks to reschedule yet. Check ClickUp first."
        )

    today = today or datetime.now(UTC).date()
    _proposing.add(run.id)
    try:
        with audit.collecting() as calls:
            try:
                result = await run_agent(
                    SCHEDULE_RECOVERY,
                    output_model=RevisedSchedule,
                    system=SYSTEM_PROMPT,
                    user=_prompt(run, wbs, today, feedback),
                    max_output_tokens=4_000,
                )
            finally:
                _record_audit(run, calls)
    finally:
        _proposing.discard(run.id)

    changes = normalise(result.data, wbs, run, today)
    run.schedule_error = None
    if not changes:
        log.info("run %s: the agent found no due dates to move", run.id)
        return None
    proposal = ScheduleProposal(
        run_id=run.id,
        summary=result.data.summary.strip(),
        changes=changes,
        trigger=trigger,
        feedback=feedback,
    )
    run.schedule_proposals.append(proposal)
    log.info("run %s: proposed a revised schedule moving %d task(s)", run.id, len(changes))
    return proposal


SYSTEM_PROMPT = """\
You are the Schedule Recovery Planner on a software project. Some tasks in the
team's ClickUp project have slipped. Propose new due dates that get the project
back on a realistic schedule, for a project manager to approve.

Rules:
- Only move tasks that are not done. Never move a done task.
- Every task that is overdue must get a new due date after today.
- A task must be due after every task it depends on, with at least its estimate
  in days between the latest dependency's due date and its own.
- Move as few tasks as possible, by as little as possible. Leave tasks that are
  still on track out of the list.
- Use the task ids exactly as given. Dates are YYYY-MM-DD.
- The summary is read by the whole team in Slack: say plainly what slipped and
  how the new dates absorb it, in two or three sentences.
"""


def _day(value: datetime | None) -> str:
    return value.date().isoformat() if value else "none"


def _prompt(run: Run, wbs: WorkBreakdownStructure, today: date, feedback: str | None) -> str:
    snapshot = run.clickup_snapshot
    lines = []
    for task in wbs.tasks:
        entry = run.clickup_tasks.get(task.id)
        live = snapshot.get(entry["id"]) if entry else None
        if live is None:
            continue
        status = live.get("status") or live.get("status_type") or "unknown"
        if live.get("status_type") in DONE_STATUS_TYPES:
            status = "done"
        lines.append(
            f"- {task.id} | {live.get('name') or task.name} | phase: {task.phase} | "
            f"estimate: {task.estimate_days} day(s) | depends on: "
            f"{', '.join(task.depends_on) or 'nothing'} | status: {status} | "
            f"due: {_day(_from_ms(live.get('due')))} | "
            f"originally planned: {_day(_from_ms(entry.get('planned_due')))}"
        )
    problems = [
        f"- {d.task_name} ({d.kind.value}): {d.message}"
        for d in run.deviations
        if d.resolved_at is None and d.kind in ALERT_KINDS
    ]
    prompt = (
        f"Project: {run.title}\nToday: {today.isoformat()}\n\n"
        "Tasks (id | name | phase | estimate | depends on | status | current due | planned):\n"
        + "\n".join(lines)
        + "\n\nProblems the monitor found:\n"
        + ("\n".join(problems) or "- none recorded")
    )
    if feedback:
        prompt += (
            "\n\nThe project manager rejected the previous proposal with this feedback; "
            f"follow it:\n{feedback}"
        )
    return prompt


def normalise(
    proposed: RevisedSchedule, wbs: WorkBreakdownStructure, run: Run, today: date
) -> list[ScheduleChange]:
    """Turn the agent's proposal into changes that are safe to apply.

    The agent's dates are a starting point, not a contract: unknown and finished
    tasks are dropped, past dates are moved to tomorrow, and any task left due
    before one of its dependencies is pushed after it. A task moved that way
    gets its own reason, so the reviewer can see the change was not the agent's.
    """
    snapshot = run.clickup_snapshot
    tasks = {t.id: t for t in wbs.tasks}
    live: dict[str, dict] = {}
    for task_id, entry in run.clickup_tasks.items():
        found = snapshot.get(entry["id"])
        if found is not None and task_id in tasks:
            live[task_id] = found

    def done(task_id: str) -> bool:
        return live.get(task_id, {}).get("status_type") in DONE_STATUS_TYPES

    current = {task_id: _from_ms(task.get("due")) for task_id, task in live.items()}
    earliest = today + timedelta(days=1)
    wanted: dict[str, tuple[date, str]] = {}
    for change in proposed.changes:
        if change.task_id not in live or done(change.task_id):
            continue
        try:
            day = date.fromisoformat(change.new_due_date.strip()[:10])
        except ValueError:
            continue
        wanted[change.task_id] = (max(day, earliest), change.reason.strip())

    # Dependencies point at earlier tasks only (a WBS rule), so one pass in
    # task order settles every chain.
    effective: dict[str, date | None] = {
        task_id: wanted[task_id][0] if task_id in wanted else (due.date() if due else None)
        for task_id, due in current.items()
    }
    for task in wbs.tasks:
        if task.id not in live or done(task.id):
            continue
        before = [
            (effective[d], d)
            for d in task.depends_on
            if d in effective and effective[d] is not None
        ]
        if not before:
            continue
        latest, blocker = max(before)
        floor = latest + timedelta(days=task.estimate_days)
        mine = effective[task.id]
        if mine is not None and mine < floor:
            effective[task.id] = floor
            wanted[task.id] = (
                floor,
                f"Moved to leave {task.estimate_days} day(s) after “{tasks[blocker].name}”.",
            )

    changes = []
    for task in wbs.tasks:
        if task.id not in wanted:
            continue
        day, reason = wanted[task.id]
        old = current.get(task.id)
        if old is not None and old.date() == day:
            continue
        changes.append(
            ScheduleChange(
                task_id=task.id,
                clickup_id=run.clickup_tasks[task.id]["id"],
                task_name=live[task.id].get("name") or task.name,
                current_due=old,
                new_due=_midnight(day),
                reason=reason or "Rescheduled.",
            )
        )
    return changes


def _record_audit(run: Run, calls: audit.Collector) -> None:
    for entry in calls.entries:
        store.add_audit(
            AuditLog(
                run_id=run.id,
                kind=entry.kind,
                target=entry.target,
                ok=entry.ok,
                duration_ms=entry.duration_ms,
                input_tokens=entry.input_tokens,
                output_tokens=entry.output_tokens,
                detail={**(entry.detail or {}), "purpose": "schedule recovery"},
                error=entry.error,
            )
        )


# ---------------------------------------------------------------- decide


async def approve(run: Run, proposal: ScheduleProposal, decided_by: str | None) -> list[str]:
    """Write the proposal's dates to ClickUp. Returns the names of tasks that failed."""
    if proposal.status != ProposalStatus.PENDING:
        raise ScheduleError("This revised schedule has already been decided.")
    # Claimed before the first await, so a double click cannot apply it twice.
    proposal.status = ProposalStatus.APPROVED
    proposal.decided_by = decided_by
    proposal.decided_at = datetime.now(UTC)

    with audit.collecting() as calls:
        try:
            failed = await ClickUpClient().set_due_dates(
                {c.clickup_id: c.new_due for c in proposal.changes}
            )
        except Exception as exc:
            proposal.status = ProposalStatus.FAILED
            proposal.error = f"{type(exc).__name__}: {exc}"
            raise ScheduleError(f"ClickUp could not be updated: {exc}") from exc
        finally:
            _record_audit(run, calls)

    for change in proposal.changes:
        if change.clickup_id in failed:
            continue
        # The approved date is the plan now, so the monitor stops calling it a move.
        run.clickup_tasks[change.task_id]["planned_due"] = int(change.new_due.timestamp() * 1000)
    if failed:
        proposal.status = ProposalStatus.FAILED
        proposal.error = "; ".join(failed.values())[:500]

    # Re-check at once, so the dashboard and the deviation log reflect the new dates.
    from app.orchestrator.stages.monitor import check_run

    try:
        await check_run(run)
    except Exception:  # noqa: BLE001 - the next loop pass will catch up
        log.exception("re-check after applying the schedule for run %s failed", run.id)
    return [c.task_name for c in proposal.changes if c.clickup_id in failed]


def reject(proposal: ScheduleProposal, decided_by: str | None, feedback: str | None) -> None:
    if proposal.status != ProposalStatus.PENDING:
        raise ScheduleError("This revised schedule has already been decided.")
    proposal.status = ProposalStatus.REJECTED
    proposal.decided_by = decided_by
    proposal.decided_at = datetime.now(UTC)
    proposal.rejection_feedback = feedback
