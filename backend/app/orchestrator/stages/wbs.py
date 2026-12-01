"""WBS — derive a dependency-aware task graph and publish it to ClickUp.

Publishing can be turned off with ``CLICKUP_ENABLED=false``. The work breakdown
is the artifact; ClickUp is where it gets *shown*. Losing access to the second —
a workspace that has not arrived yet, or a Space with dependencies switched
off — should not cost the first, and the dashboard renders the task
graph with its dependencies either way.

Opt-out rather than automatic: a missing token with publishing still enabled is
almost always a misconfiguration, and silently skipping it would hide that until
the demo.
"""

from __future__ import annotations

import json
import logging

from app import projects
from app.config import settings
from app.integrations.clickup import ClickUpClient
from app.llm.crew import WBS_SPECIALIST, run_agent
from app.models import ArtifactKind, StageKind
from app.orchestrator.base import (
    ProducedArtifact,
    StageContext,
    StageFailed,
    StageResult,
    artifact_data,
    revision_context,
)
from app.orchestrator.stages.monitor import snapshot_task
from app.schemas.wbs import WorkBreakdownStructure

log = logging.getLogger(__name__)

SYSTEM = """You are a delivery manager creating a work-breakdown structure from an approved plan.
Return a feasible flat task graph. Each task must have a unique stable id. Dependencies may only
refer to earlier task ids; never create cycles. Keep this FYP-sized and practical to deliver."""

FEEDBACK_TEMPLATE = """\

The project manager reviewed the previous work breakdown and asked for changes:

<feedback>
{feedback}
</feedback>

Revise the work breakdown accordingly. Task ids, dependencies and the rules
above still apply.
"""


class WbsStage:
    """Stage 3: break the approved plan into tasks and publish them to ClickUp."""

    kind = StageKind.WBS

    async def run(self, ctx: StageContext) -> StageResult:
        """Generate the WBS, check its dependencies, then publish it (if enabled).

        After publishing, the tasks are read back from ClickUp and stored as the
        baseline the monitor later compares against to detect slips and edits.
        """
        plan = artifact_data(ctx.run, ArtifactKind.PLAN)
        requirements = artifact_data(ctx.run, ArtifactKind.REQUIREMENTS)
        prompt = (
            "Approved plan:\n"
            + json.dumps(plan, indent=2)
            + "\n\nValidated requirements:\n"
            + json.dumps(requirements, indent=2)
        )
        if ctx.feedback:
            prompt += revision_context(ctx.run, ArtifactKind.WBS)
            prompt += FEEDBACK_TEMPLATE.format(feedback=ctx.feedback)

        result = await run_agent(
            WBS_SPECIALIST,
            output_model=WorkBreakdownStructure,
            system=SYSTEM,
            user=prompt,
            max_output_tokens=16_000,
        )
        wbs = result.data
        self._validate_dependencies(wbs)

        dependencies = sum(len(task.depends_on) for task in wbs.tasks)
        run_updates: dict[str, object] = {}

        if settings.clickup_enabled:
            clickup = ClickUpClient()
            project = projects.for_run(ctx.run)
            if project is not None:
                # The project's own list, chosen when the project was created.
                list_id = project.clickup_list_id
                url, preexisting = await clickup.publish_to_list(list_id, wbs)
                folder_id = None
                baseline = await _read_back(clickup, list_id=list_id, skip=set(preexisting))
            else:
                # A channel with no project: a new folder, one list per phase.
                list_id, preexisting = None, []
                folder_id, url = await clickup.publish(ctx.run.title, wbs)
                baseline = await _read_back(clickup, folder_id=folder_id)
            run_updates = {
                "clickup_folder_id": folder_id,
                "clickup_list_id": list_id,
                "clickup_preexisting": preexisting,
                "clickup_url": url,
                "clickup_tasks": clickup.published,
                # Edits made in ClickUp later are measured against this.
                "clickup_baseline": baseline,
                "clickup_snapshot": baseline,
                # A re-published WBS is a new plan: start monitoring it afresh.
                "deviations": [],
                "last_monitored_at": None,
                "monitor_error": None,
            }
            summary = f"Published {len(wbs.tasks)} tasks to ClickUp"
        else:
            # The work breakdown is the artifact; ClickUp is where it gets shown.
            # Losing the second must not cost the first.
            log.info("CLICKUP_ENABLED is false; keeping the WBS without publishing it")
            summary = (
                f"{len(wbs.tasks)} tasks with {dependencies} dependencies "
                "(ClickUp publishing is turned off)"
            )

        return StageResult(
            artifacts=[
                ProducedArtifact(
                    kind=ArtifactKind.WBS,
                    name="Work breakdown structure",
                    data=wbs.model_dump(mode="json"),
                )
            ],
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            run_updates=run_updates,
            summary=summary,
        )

    @staticmethod
    def _validate_dependencies(wbs: WorkBreakdownStructure) -> None:
        """Reject duplicate ids and any dependency on a task not listed earlier.

        Requiring dependencies to point backwards guarantees there are no cycles,
        so the tasks can be published to ClickUp in order and every dependency
        already exists when it is linked.
        """
        seen: set[str] = set()
        for task in wbs.tasks:
            if task.id in seen:
                raise StageFailed(f"WBS contains duplicate task id {task.id}.", retryable=False)
            invalid = set(task.depends_on) - seen
            if invalid:
                raise StageFailed(
                    f"WBS task {task.id} has forward or unknown dependencies: {sorted(invalid)}.",
                    retryable=False,
                )
            seen.add(task.id)


async def _read_back(
    clickup: ClickUpClient,
    *,
    folder_id: str | None = None,
    list_id: str | None = None,
    skip: set[str] | None = None,
) -> dict[str, dict]:
    """The published tasks as ClickUp now holds them, or {} if that read fails.

    Best effort: the publish itself succeeded, and the monitor takes the
    baseline on its first check instead. ``skip`` leaves out tasks that were in
    the list before publishing.
    """
    try:
        tasks = await clickup.fetch_tasks(folder_id, list_id=list_id)
    except Exception as exc:  # noqa: BLE001 - must not fail a successful publish
        log.warning("could not read back the published ClickUp tasks: %s", exc)
        return {}
    skip = skip or set()
    return {task_id: snapshot_task(task) for task_id, task in tasks.items() if task_id not in skip}
