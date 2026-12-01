"""MONITOR — watch the published ClickUp project and log deviations from the plan.

Unlike INGEST / PLAN / WBS this is not a pipeline stage: a stage runs once, but
monitoring has to keep going after the run is COMPLETE. :func:`monitor_loop` runs as a
background task in the API process, next to the Slack listener, and calls
:func:`check_run` for every run that has been published to ClickUp. Like the runs
themselves, deviations live in memory and are lost on restart.

A check compares the plan (planned due dates and dependencies saved at publish time) with
what ClickUp reports now, and reconciles the run's deviation log:

* OVERDUE             — due date has passed and the task is not done
* DUE_SOON            — at risk: due within MONITOR_DUE_SOON_DAYS and not started
* DUE_DATE_MOVED     — someone changed the due date away from the planned one
* DEPENDENCY_LATE     — a task is waiting on a dependency that is overdue
* TASK_REMOVED        — the task no longer exists in ClickUp
* TASK_RENAMED        — the task's name was edited in ClickUp
* DESCRIPTION_CHANGED — the task's description was edited in ClickUp
* TASK_ADDED          — a task exists in the project folder that the plan never had

Edits are measured against a baseline: every task as ClickUp held it right
after publishing (ClickUp rewrites what it is sent, so the WBS itself is not a
fair comparison). Each check also keeps a snapshot of the live tasks, which the
dashboard's work-breakdown page shows.

A deviation stays open while it holds and is stamped ``resolved_at`` once it stops holding,
so the dashboard shows both what is wrong now and what was wrong earlier.

Each newly opened deviation is handed to :mod:`app.orchestrator.schedule`, which
alerts the team in Slack and, when a task has slipped, has the Schedule Recovery
agent propose a revised schedule for approval.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta

from app.config import settings
from app.integrations.clickup import ClickUpClient
from app.models import ArtifactKind, AuditLog, Deviation, DeviationKind, Run
from app.orchestrator import schedule
from app.orchestrator.base import StageFailed, artifact_data
from app.schemas.wbs import WorkBreakdownStructure
from app.store import store

log = logging.getLogger(__name__)

#: A due date counts as moved only past this tolerance (ClickUp may shift by timezone).
MOVED_TOLERANCE = timedelta(hours=24)
#: Past this long overdue, an OVERDUE deviation is critical rather than a warning.
CRITICAL_AFTER = timedelta(days=3)
DONE_STATUS_TYPES = {"done", "closed"}
#: ClickUp's status type for a task nobody has started ("to do").
NOT_STARTED_TYPES = {"open"}

Key = tuple[DeviationKind, str]


def _from_ms(value: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, UTC)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _is_done(task: dict) -> bool:
    status = task.get("status") or {}
    return str(status.get("type", "")).lower() in DONE_STATUS_TYPES


def _plain(text: object) -> str:
    """Whitespace-normalised text, so re-wrapping is not mistaken for an edit."""
    return " ".join(str(text or "").split())


def snapshot_task(task: dict) -> dict:
    """The parts of a ClickUp task the dashboard shows and edits are judged on."""
    status = task.get("status") or {}
    return {
        "id": str(task.get("id")),
        "name": (task.get("name") or "").strip(),
        "description": (task.get("text_content") or task.get("description") or "").strip(),
        "status": status.get("status") or "",
        "status_type": str(status.get("type") or "").lower(),
        "status_color": status.get("color") or "",
        "list": (task.get("list") or {}).get("name") or "",
        "assignees": [
            a.get("username") or a.get("email") or "" for a in task.get("assignees") or []
        ],
        "due": task.get("due_date"),
        "priority": (task.get("priority") or {}).get("priority"),
        "parent": task.get("parent"),
        "url": task.get("url"),
        "updated": task.get("date_updated"),
    }


def detect(
    wbs: WorkBreakdownStructure,
    published: dict[str, dict],
    clickup_tasks: dict[str, dict],
    now: datetime,
    baseline: dict[str, dict] | None = None,
    due_soon: timedelta | None = None,
    preexisting: set[str] | None = None,
) -> dict[Key, Deviation]:
    """Return the deviations that hold right now, keyed by (kind, task id).

    Planned tasks are keyed by their WBS id; tasks added in ClickUp by their
    ClickUp id, since the plan has no id for them.
    """
    found: dict[Key, Deviation] = {}
    overdue: set[str] = set()
    live: dict[str, dict] = {}
    baseline = baseline or {}
    if due_soon is None:
        due_soon = timedelta(days=settings.monitor_due_soon_days)

    for wbs_task in wbs.tasks:
        entry = published.get(wbs_task.id)
        if entry is None:
            continue
        task = clickup_tasks.get(entry["id"])
        planned = _from_ms(entry.get("planned_due"))

        if task is None:
            found[(DeviationKind.TASK_REMOVED, wbs_task.id)] = Deviation(
                kind=DeviationKind.TASK_REMOVED,
                task_id=wbs_task.id,
                task_name=wbs_task.name,
                message="This task no longer exists in ClickUp.",
                severity="critical",
                planned_due=planned,
            )
            continue

        live[wbs_task.id] = task
        before = baseline.get(entry["id"])
        if before is not None:
            now_task = snapshot_task(task)
            if _plain(now_task["name"]) != _plain(before["name"]):
                found[(DeviationKind.TASK_RENAMED, wbs_task.id)] = Deviation(
                    kind=DeviationKind.TASK_RENAMED,
                    task_id=wbs_task.id,
                    task_name=now_task["name"] or wbs_task.name,
                    message=f"Renamed in ClickUp from “{before['name']}”.",
                    severity="info",
                    planned_due=planned,
                )
            if _plain(now_task["description"]) != _plain(before["description"]):
                found[(DeviationKind.DESCRIPTION_CHANGED, wbs_task.id)] = Deviation(
                    kind=DeviationKind.DESCRIPTION_CHANGED,
                    task_id=wbs_task.id,
                    task_name=now_task["name"] or wbs_task.name,
                    message="The task description was edited in ClickUp.",
                    severity="info",
                    planned_due=planned,
                )
        if _is_done(task):
            continue

        actual = _from_ms(task.get("due_date"))
        if actual is not None and actual < now:
            days = max((now - actual).days, 0)
            overdue.add(wbs_task.id)
            found[(DeviationKind.OVERDUE, wbs_task.id)] = Deviation(
                kind=DeviationKind.OVERDUE,
                task_id=wbs_task.id,
                task_name=wbs_task.name,
                message=(
                    f"Due {actual:%d %b %Y} and not done"
                    + (f" ({days} day(s) late)." if days else " (due today).")
                ),
                severity="critical" if now - actual >= CRITICAL_AFTER else "warning",
                planned_due=planned,
                actual_due=actual,
            )
        elif (
            actual is not None
            and due_soon > timedelta(0)
            and actual - now <= due_soon
            and str((task.get("status") or {}).get("type", "")).lower() in NOT_STARTED_TYPES
        ):
            hours = (actual - now).total_seconds() / 3600
            when = "today" if hours < 24 else f"in {max(round(hours / 24), 1)} day(s)"
            found[(DeviationKind.DUE_SOON, wbs_task.id)] = Deviation(
                kind=DeviationKind.DUE_SOON,
                task_id=wbs_task.id,
                task_name=wbs_task.name,
                message=f"Due {when} ({actual:%d %b %Y}) and not started yet.",
                planned_due=planned,
                actual_due=actual,
            )

        if planned is not None and (actual is None or abs(actual - planned) >= MOVED_TOLERANCE):
            where = f"moved to {actual:%d %b %Y}" if actual else "removed"
            found[(DeviationKind.DUE_DATE_MOVED, wbs_task.id)] = Deviation(
                kind=DeviationKind.DUE_DATE_MOVED,
                task_id=wbs_task.id,
                task_name=wbs_task.name,
                message=f"Planned for {planned:%d %b %Y}; due date was {where} in ClickUp.",
                planned_due=planned,
                actual_due=actual,
            )

    names = {t.id: t.name for t in wbs.tasks}
    for wbs_task in wbs.tasks:
        if wbs_task.id not in live or _is_done(live[wbs_task.id]):
            continue
        late = [dep for dep in wbs_task.depends_on if dep in overdue]
        if late:
            found[(DeviationKind.DEPENDENCY_LATE, wbs_task.id)] = Deviation(
                kind=DeviationKind.DEPENDENCY_LATE,
                task_id=wbs_task.id,
                task_name=wbs_task.name,
                message="Waiting on overdue task(s): " + ", ".join(names[d] for d in late) + ".",
                planned_due=_from_ms(published[wbs_task.id].get("planned_due")),
            )

    planned_ids = {entry["id"] for entry in published.values()}
    # Tasks the team already had in the project's list are theirs, not additions.
    planned_ids |= preexisting or set()
    for clickup_id, task in clickup_tasks.items():
        if clickup_id in planned_ids:
            continue
        added = snapshot_task(task)
        where = f" to {added['list']}" if added["list"] else ""
        found[(DeviationKind.TASK_ADDED, clickup_id)] = Deviation(
            kind=DeviationKind.TASK_ADDED,
            task_id=clickup_id,
            task_name=added["name"] or "Untitled task",
            message=f"Added{where} in ClickUp; it is not part of the approved plan.",
            severity="info",
            actual_due=_from_ms(added["due"]),
        )
    return found


def reconcile(
    run: Run, current: dict[Key, Deviation], now: datetime
) -> tuple[list[Deviation], int]:
    """Fold ``current`` into ``run.deviations``; return (newly opened, number resolved)."""
    opened: list[Deviation] = []
    resolved = 0
    open_ones = {(d.kind, d.task_id): d for d in run.deviations if d.resolved_at is None}

    for key, deviation in current.items():
        existing = open_ones.get(key)
        if existing is None:
            deviation.detected_at = now
            run.deviations.append(deviation)
            opened.append(deviation)
        else:
            existing.message = deviation.message
            existing.severity = deviation.severity
            existing.actual_due = deviation.actual_due

    for key, existing in open_ones.items():
        if key not in current:
            existing.resolved_at = now
            resolved += 1
    return opened, resolved


def _wbs_of(run: Run) -> WorkBreakdownStructure | None:
    try:
        return WorkBreakdownStructure.model_validate(artifact_data(run, ArtifactKind.WBS))
    except StageFailed:
        return None


async def check_run(run: Run, client: ClickUpClient | None = None) -> bool:
    """Run one monitoring pass over ``run``. Returns False if it was not monitorable."""
    wbs = _wbs_of(run)
    target = run.clickup_list_id or run.clickup_folder_id
    if not (target and run.clickup_tasks and wbs):
        return False

    started = time.perf_counter()
    now = datetime.now(UTC)
    try:
        tasks = await (client or ClickUpClient()).fetch_tasks(
            run.clickup_folder_id, list_id=run.clickup_list_id
        )
    except Exception as exc:  # noqa: BLE001 - a flaky ClickUp must not stop the loop
        run.monitor_error = f"{type(exc).__name__}: {exc}"
        store.add_audit(
            AuditLog(
                run_id=run.id,
                kind="monitor",
                target=target,
                ok=False,
                duration_ms=int((time.perf_counter() - started) * 1000),
                error=run.monitor_error,
            )
        )
        log.warning("monitor check of run %s failed: %s", run.id, run.monitor_error)
        return True

    preexisting = set(run.clickup_preexisting)
    snapshot = {
        task_id: snapshot_task(task)
        for task_id, task in tasks.items()
        if task_id not in preexisting
    }
    if not run.clickup_baseline:
        # Normally taken at publish time; this covers a publish whose own
        # read-back failed. Edits made before now cannot be told apart.
        planned_ids = {entry["id"] for entry in run.clickup_tasks.values()}
        run.clickup_baseline = {k: v for k, v in snapshot.items() if k in planned_ids}
    run.clickup_snapshot = snapshot

    current = detect(
        wbs, run.clickup_tasks, tasks, now, run.clickup_baseline, preexisting=preexisting
    )
    opened, resolved = reconcile(run, current, now)
    run.monitor_error = None
    run.last_monitored_at = now
    store.add_audit(
        AuditLog(
            run_id=run.id,
            kind="monitor",
            target=target,
            duration_ms=int((time.perf_counter() - started) * 1000),
            detail={"tasks": len(tasks), "opened": len(opened), "resolved": resolved},
        )
    )
    if opened or resolved:
        log.info("run %s monitor: %d new deviation(s), %d resolved", run.id, len(opened), resolved)
    # Alerting and proposing a revised schedule run in the background.
    schedule.after_check(run, opened)
    return True


async def monitor_loop() -> None:
    """Check every published run forever, every ``MONITOR_INTERVAL_SECONDS``."""
    interval = max(settings.monitor_interval_seconds, 30)
    log.info("ClickUp monitor running every %ds", interval)
    while True:
        for run in store.list_runs():
            try:
                await check_run(run)
            except Exception:  # noqa: BLE001 - one bad run must not stop the loop
                log.exception("monitor check of run %s raised", run.id)
        await asyncio.sleep(interval)
