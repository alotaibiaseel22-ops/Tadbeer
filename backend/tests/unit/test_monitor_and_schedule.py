"""Unit tests: deviation detection, reconciliation and schedule normalisation (FR-10, FR-6.4)."""

from datetime import UTC, date, datetime, timedelta

from app.models import DeviationKind, Run
from app.orchestrator import schedule
from app.orchestrator.stages import monitor
from app.schemas.schedule import ProposedDueDate, RevisedSchedule
from app.schemas.wbs import WbsTask, WorkBreakdownStructure

NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)


def ms(dt):
    return int(dt.timestamp() * 1000)


def task(id_, depends_on=(), estimate=2):
    return WbsTask(
        id=id_,
        phase="Build",
        name=f"Task {id_}",
        description="d",
        owner_role="Dev",
        estimate_days=estimate,
        depends_on=list(depends_on),
        constraints=[],
    )


WBS = WorkBreakdownStructure(project_summary="s", tasks=[task("a"), task("b", ["a"])])


def clickup(id_, due, status="in progress", type_="custom", name=None):
    return {
        "id": id_,
        "name": name or f"Task {id_[-1]}",
        "due_date": str(ms(due)),
        "status": {"status": status, "type": type_},
    }


def published(a_due, b_due):
    return {
        "a": {"id": "cu-a", "planned_due": ms(a_due)},
        "b": {"id": "cu-b", "planned_due": ms(b_due)},
    }


def kinds(found):
    return {(k.value, t) for k, t in found}


def test_on_track_plan_has_no_deviations():
    a, b = NOW + timedelta(days=5), NOW + timedelta(days=9)
    found = monitor.detect(
        WBS, published(a, b), {"cu-a": clickup("cu-a", a), "cu-b": clickup("cu-b", b)}, NOW
    )
    assert found == {}


def test_overdue_task_and_blocked_dependant():
    a, b = NOW - timedelta(days=4), NOW + timedelta(days=5)
    found = monitor.detect(
        WBS, published(a, b), {"cu-a": clickup("cu-a", a), "cu-b": clickup("cu-b", b)}, NOW
    )
    assert ("OVERDUE", "a") in kinds(found)
    assert ("DEPENDENCY_LATE", "b") in kinds(found)
    assert found[(DeviationKind.OVERDUE, "a")].severity == "critical"  # 4 days > 3


def test_done_task_is_never_overdue():
    a, b = NOW - timedelta(days=4), NOW + timedelta(days=5)
    tasks = {"cu-a": clickup("cu-a", a, "complete", "closed"), "cu-b": clickup("cu-b", b)}
    assert monitor.detect(WBS, published(a, b), tasks, NOW) == {}


def test_due_soon_only_when_not_started():
    a, b = NOW + timedelta(days=1), NOW + timedelta(days=9)
    started = {"cu-a": clickup("cu-a", a), "cu-b": clickup("cu-b", b)}
    not_started = {"cu-a": clickup("cu-a", a, "to do", "open"), "cu-b": clickup("cu-b", b)}
    assert monitor.detect(WBS, published(a, b), started, NOW, due_soon=timedelta(days=2)) == {}
    found = monitor.detect(WBS, published(a, b), not_started, NOW, due_soon=timedelta(days=2))
    assert kinds(found) == {("DUE_SOON", "a")}


def test_removed_moved_and_added_tasks():
    a, b = NOW + timedelta(days=5), NOW + timedelta(days=9)
    tasks = {
        "cu-b": clickup("cu-b", b + timedelta(days=3)),
        "cu-x": clickup("cu-x", b, name="Extra"),
    }
    found = kinds(monitor.detect(WBS, published(a, b), tasks, NOW))
    assert found == {("TASK_REMOVED", "a"), ("DUE_DATE_MOVED", "b"), ("TASK_ADDED", "cu-x")}


def test_preexisting_tasks_are_not_reported_as_added():
    a, b = NOW + timedelta(days=5), NOW + timedelta(days=9)
    tasks = {"cu-a": clickup("cu-a", a), "cu-b": clickup("cu-b", b), "cu-old": clickup("cu-old", b)}
    assert monitor.detect(WBS, published(a, b), tasks, NOW, preexisting={"cu-old"}) == {}


def test_rename_detected_against_baseline():
    a, b = NOW + timedelta(days=5), NOW + timedelta(days=9)
    tasks = {"cu-a": clickup("cu-a", a, name="New name"), "cu-b": clickup("cu-b", b)}
    baseline = {
        k: monitor.snapshot_task(v)
        for k, v in {"cu-a": clickup("cu-a", a), "cu-b": clickup("cu-b", b)}.items()
    }
    assert kinds(monitor.detect(WBS, published(a, b), tasks, NOW, baseline)) == {
        ("TASK_RENAMED", "a")
    }


def test_reconcile_opens_once_and_resolves():
    run = Run()
    a, b = NOW - timedelta(days=1), NOW + timedelta(days=5)
    tasks = {"cu-a": clickup("cu-a", a), "cu-b": clickup("cu-b", b)}
    first = monitor.detect(WBS, published(a, b), tasks, NOW)
    opened, resolved = monitor.reconcile(run, first, NOW)
    assert len(opened) == 2 and resolved == 0
    again = monitor.detect(WBS, published(a, b), tasks, NOW + timedelta(minutes=5))
    opened, resolved = monitor.reconcile(run, again, NOW + timedelta(minutes=5))
    assert opened == [] and resolved == 0  # one alert, not one per check
    opened, resolved = monitor.reconcile(run, {}, NOW + timedelta(minutes=10))
    assert opened == [] and resolved == 2
    assert all(d.resolved_at for d in run.deviations)


def _run_with_snapshot(a_due, b_due):
    run = Run()
    run.clickup_tasks = published(a_due, b_due)
    run.clickup_snapshot = {
        "cu-a": monitor.snapshot_task(clickup("cu-a", a_due)),
        "cu-b": monitor.snapshot_task(clickup("cu-b", b_due)),
    }
    return run


def test_schedule_pushes_dependants_after_their_blocker():
    today = NOW.date()
    run = _run_with_snapshot(NOW - timedelta(days=2), NOW + timedelta(days=2))
    proposal = RevisedSchedule(
        summary="s",
        changes=[
            ProposedDueDate(
                task_id="a", new_due_date=str(today + timedelta(days=5)), reason="late"
            ),
        ],
    )
    changes = {c.task_id: c for c in schedule.normalise(proposal, WBS, run, today)}
    assert changes["a"].new_due.date() == today + timedelta(days=5)
    assert changes["b"].new_due.date() == today + timedelta(days=7)  # a + 2-day estimate


def test_schedule_moves_past_dates_to_tomorrow_and_drops_unknown_tasks():
    today = NOW.date()
    run = _run_with_snapshot(NOW - timedelta(days=2), NOW + timedelta(days=20))
    proposal = RevisedSchedule(
        summary="s",
        changes=[
            ProposedDueDate(task_id="a", new_due_date=str(date(2020, 1, 1)), reason="x"),
            ProposedDueDate(task_id="ghost", new_due_date=str(today), reason="x"),
        ],
    )
    changes = schedule.normalise(proposal, WBS, run, today)
    assert [c.task_id for c in changes] == ["a"]
    assert changes[0].new_due.date() == today + timedelta(days=1)
