"""A revised schedule, as proposed by the Schedule Recovery agent."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProposedDueDate(BaseModel):
    task_id: str = Field(description="Local WBS task id from the task list, for example build-03")
    new_due_date: str = Field(description="New due date as YYYY-MM-DD, after today")
    reason: str = Field(description="One short sentence on why this date moves")


class RevisedSchedule(BaseModel):
    summary: str = Field(
        description="Two or three sentences for the team: what slipped, and how the plan recovers"
    )
    changes: list[ProposedDueDate] = Field(
        description="Only the tasks whose due date should change; leave on-track tasks out"
    )
