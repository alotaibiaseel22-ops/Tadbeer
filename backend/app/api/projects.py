"""Projects: create, list, edit and delete, and check their links.

Every signed-in user can see every project, since a team works on them together,
but only a project's owner can change or delete it. Creating or editing a project
checks its Slack channel, ClickUp list and GitHub repository (see
:mod:`app.integrations.linkcheck`) and returns what was found. A failed check
does not block saving: the owner may be fixing access in the other tool at the
same time, and the dashboard shows what still needs doing.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app import projects, users
from app.api.auth import current_user
from app.integrations.linkcheck import check_project
from app.models import Run
from app.store import store

router = APIRouter(prefix="/api/projects", tags=["projects"])


class ProjectIn(BaseModel):
    """Body of POST /api/projects. Every link is required when creating."""

    name: str
    description: str = ""
    slack_channel_id: str
    clickup_list_id: str
    github_repo: str


class ProjectPatch(BaseModel):
    """Body of PATCH: only the fields sent are changed; None means "leave as is"."""

    name: str | None = None
    description: str | None = None
    slack_channel_id: str | None = None
    clickup_list_id: str | None = None
    github_repo: str | None = None


class LinkCheckOut(BaseModel):
    service: str
    status: str
    detail: str
    name: str | None
    url: str | None


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    owner_id: str
    owner_username: str | None
    owner_name: str | None
    is_owner: bool
    slack_channel_id: str
    clickup_list_id: str
    github_repo: str
    github_url: str
    created_at: str
    updated_at: str
    #: Pipeline runs for this project held by the backend (in memory, since its last start).
    run_count: int
    latest_run_id: str | None
    latest_run_status: str | None
    #: Present on create, edit and verify.
    checks: list[LinkCheckOut] | None = None


def _runs_for(project_id: str) -> list[Run]:
    """This project's runs, newest first (the order the store keeps them in)."""
    return [run for run in store.list_runs() if run.project_id == project_id]


def _out(
    project: projects.Project, viewer: users.User, owners: dict[str, users.User], checks=None
) -> ProjectOut:
    """Build the API response for one project as seen by ``viewer``.

    ``owners`` is passed in so listing many projects reads users.json once,
    not once per project. ``is_owner`` lets the dashboard hide edit buttons.
    """
    owner = owners.get(project.owner_id)
    runs = _runs_for(project.id)
    latest = runs[0] if runs else None
    return ProjectOut(
        id=project.id,
        name=project.name,
        description=project.description,
        owner_id=project.owner_id,
        owner_username=owner.username if owner else None,
        owner_name=(owner.full_name or owner.username) if owner else None,
        is_owner=project.owner_id == viewer.id,
        slack_channel_id=project.slack_channel_id,
        clickup_list_id=project.clickup_list_id,
        github_repo=project.github_repo,
        github_url=f"https://github.com/{project.github_repo}",
        created_at=project.created_at,
        updated_at=project.updated_at,
        run_count=len(runs),
        latest_run_id=str(latest.id) if latest else None,
        latest_run_status=latest.status.value if latest else None,
        checks=[LinkCheckOut(**c.as_dict()) for c in checks] if checks is not None else None,
    )


def _owners() -> dict[str, users.User]:
    """Users by id, for showing owner names. An unreadable users.json just hides
    the names instead of failing the whole request."""
    try:
        return {u.id: u for u in users.load_users()}
    except users.UsersFileError:
        return {}


def _file_failure(exc: Exception) -> HTTPException:
    """Report a broken projects.json as a 500 carrying the reason."""
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


async def _load(project_id: str) -> projects.Project:
    """Fetch one project or raise 404.

    File access runs in a worker thread so it does not block the event loop,
    which is also serving Slack and the monitor.
    """
    try:
        project = await asyncio.to_thread(projects.get_project, project_id)
    except projects.ProjectsFileError as exc:
        raise _file_failure(exc) from exc
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _owned(project: projects.Project, user: users.User) -> None:
    """Raise 403 unless ``user`` owns ``project`` (required to edit or delete)."""
    if project.owner_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the project's owner can change or delete it.",
        )


@router.get("", response_model=list[ProjectOut])
async def list_projects(user: users.User = Depends(current_user)) -> list[ProjectOut]:
    try:
        found = await asyncio.to_thread(projects.load_projects)
    except projects.ProjectsFileError as exc:
        raise _file_failure(exc) from exc
    owners = _owners()
    return [_out(p, user, owners) for p in sorted(found, key=lambda p: p.name.casefold())]


@router.post("", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectIn, user: users.User = Depends(current_user)) -> ProjectOut:
    try:
        project = await asyncio.to_thread(projects.create_project, user.id, body.model_dump())
    except projects.LinkInUse as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except projects.InvalidProject as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except projects.ProjectsFileError as exc:
        raise _file_failure(exc) from exc
    return _out(project, user, _owners(), await check_project(project))


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: str, user: users.User = Depends(current_user)) -> ProjectOut:
    return _out(await _load(project_id), user, _owners())


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: str, body: ProjectPatch, user: users.User = Depends(current_user)
) -> ProjectOut:
    _owned(await _load(project_id), user)
    try:
        project = await asyncio.to_thread(
            projects.update_project, project_id, body.model_dump(exclude_none=True)
        )
    except projects.LinkInUse as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except projects.InvalidProject as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except projects.ProjectsFileError as exc:
        raise _file_failure(exc) from exc
    return _out(project, user, _owners(), await check_project(project))


@router.post("/{project_id}/verify", response_model=ProjectOut)
async def verify_project(project_id: str, user: users.User = Depends(current_user)) -> ProjectOut:
    """Re-check the project's links, for example after inviting the bot to its channel."""
    project = await _load(project_id)
    return _out(project, user, _owners(), await check_project(project))


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(project_id: str, user: users.User = Depends(current_user)) -> None:
    """Delete the project record. Its ClickUp tasks and GitHub commits are left as they are."""
    _owned(await _load(project_id), user)
    try:
        await asyncio.to_thread(projects.delete_project, project_id)
    except projects.ProjectsFileError as exc:
        raise _file_failure(exc) from exc
