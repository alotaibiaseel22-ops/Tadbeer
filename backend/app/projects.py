"""Projects, kept in ``projects.json``.

A project is what a user creates on the dashboard before any work starts. It
links the three places the agent works in:

* **one Slack channel**: where the team discusses the project. Running
  ``/pm start`` there starts a pipeline run for this project.
* **one ClickUp list**: where the work breakdown is published as tasks.
* **one GitHub repository**: where the generated prototype is committed.

Each of those belongs to at most one project, so a channel, list or repository
always resolves to a single project. Projects persist across restarts; the
pipeline runs started for them are held in memory (:mod:`app.store`) and refer
to their project by id.

The file is written the same way as ``users.json`` (see :mod:`app.jsonstore`).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings
from app.jsonstore import write_atomic

log = logging.getLogger(__name__)

FILE_VERSION = 1
MAX_NAME_LENGTH = 80
MAX_DESCRIPTION_LENGTH = 1000

_lock = threading.RLock()


class ProjectsFileError(RuntimeError):
    """projects.json exists but cannot be trusted: unreadable or malformed."""


class InvalidProject(ValueError):
    """A project field that cannot be accepted; the message says why."""


class LinkInUse(InvalidProject):
    """The channel, list or repository already belongs to another project."""


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    owner_id: str
    slack_channel_id: str
    clickup_list_id: str
    github_repo: str  # "owner/name"
    created_at: str
    updated_at: str
    description: str = ""


LINK_FIELDS = ("slack_channel_id", "clickup_list_id", "github_repo")
LINK_LABEL = {
    "slack_channel_id": "Slack channel",
    "clickup_list_id": "ClickUp list",
    "github_repo": "GitHub repository",
}


# --- normalising what people paste ---------------------------------------


def parse_slack_channel(value: str) -> str:
    """A channel id from an id or a channel link (…/archives/C0123ABCD or …/client/T…/C…)."""
    value = value.strip()
    match = re.search(r"(?<![A-Z0-9])([CG][A-Z0-9]{8,})(?![A-Z0-9])", value)
    if not match:
        raise InvalidProject(
            "Enter the Slack channel's ID (starts with C, for example C0123ABCD45) or its link. "
            "In Slack: open the channel, click its name, and copy the Channel ID at the bottom."
        )
    return match.group(1)


def parse_clickup_list(value: str) -> str:
    """A list id from an id or a list link (…/v/li/901234567 or …/v/l/6-901234567-1)."""
    value = value.strip()
    if value.isdigit():
        return value
    for pattern in (r"/li/(\d+)", r"/l/\d+-(\d+)-\d+", r"/l/(\d+)"):
        match = re.search(pattern, value)
        if match:
            return match.group(1)
    raise InvalidProject(
        "Enter the ClickUp list's ID or its link. In ClickUp: open the list and copy the "
        "address from the browser (it contains /li/ followed by the ID)."
    )


def parse_github_repo(value: str) -> str:
    """``owner/name`` from that form or a repository link."""
    value = value.strip()
    value = re.sub(r"^(https?://)?(www\.)?github\.com/", "", value)
    value = re.sub(r"(\.git)?/?$", "", value)
    match = re.fullmatch(r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})", value)
    if not match:
        raise InvalidProject(
            "Enter the GitHub repository as owner/name (for example sara/tadbeer-demo) or its link."
        )
    return f"{match.group(1)}/{match.group(2)}"


def _clean(values: dict[str, object], *, partial: bool) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    parsers = {
        "slack_channel_id": parse_slack_channel,
        "clickup_list_id": parse_clickup_list,
        "github_repo": parse_github_repo,
    }
    for name in ("name", "description", *LINK_FIELDS):
        raw = values.get(name)
        if raw is None:
            if not partial and name != "description":
                raise InvalidProject(f"{LINK_LABEL.get(name, 'Project name')} is required.")
            continue
        text = str(raw).strip()
        if name == "name":
            if not text:
                raise InvalidProject("Project name is required.")
            if len(text) > MAX_NAME_LENGTH:
                raise InvalidProject(f"Project name is longer than {MAX_NAME_LENGTH} characters.")
        elif name == "description":
            if len(text) > MAX_DESCRIPTION_LENGTH:
                raise InvalidProject(
                    f"Description is longer than {MAX_DESCRIPTION_LENGTH} characters."
                )
        else:
            if not text:
                raise InvalidProject(f"{LINK_LABEL[name]} is required.")
            text = parsers[name](text)
        cleaned[name] = text
    return cleaned


# --- the file ------------------------------------------------------------


def _path(path: Path | None) -> Path:
    return Path(path) if path is not None else Path(settings.projects_file)


def load_projects(path: Path | None = None) -> list[Project]:
    """Every project in the file, oldest first. A missing file is an empty one."""
    path = _path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        raise ProjectsFileError(f"{path} could not be read: {exc}") from exc
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProjectsFileError(f"{path} is not valid JSON ({exc}). Fix it or delete it.") from exc

    records = document.get("projects") if isinstance(document, dict) else None
    if not isinstance(records, list):
        raise ProjectsFileError(f'{path} must be a JSON object with a "projects" list')

    known = {f.name for f in fields(Project)}
    projects: list[Project] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ProjectsFileError(f"{path}: project #{index} is not an object")
        try:
            project = Project(**{name: record[name] for name in known if name in record})
        except TypeError as exc:
            raise ProjectsFileError(f"{path}: project #{index} is missing a field ({exc})") from exc
        if not all(isinstance(v, str) for v in asdict(project).values()):
            raise ProjectsFileError(f"{path}: project #{index} has a non-text field")
        projects.append(project)
    return projects


def _write(projects: list[Project], path: Path) -> None:
    document = {"version": FILE_VERSION, "projects": [asdict(p) for p in projects]}
    write_atomic(path, json.dumps(document, indent=2) + "\n")


def _check_unique(projects: list[Project], candidate: dict[str, str], own_id: str | None) -> None:
    for other in projects:
        if other.id == own_id:
            continue
        for name in LINK_FIELDS:
            value = candidate.get(name)
            if value and getattr(other, name).casefold() == value.casefold():
                raise LinkInUse(
                    f"That {LINK_LABEL[name]} is already linked to the project “{other.name}”. "
                    "Each one can belong to only one project."
                )


# --- operations ----------------------------------------------------------


def get_project(project_id: str, path: Path | None = None) -> Project | None:
    return next((p for p in load_projects(path) if p.id == project_id), None)


def find_by_channel(channel_id: str, path: Path | None = None) -> Project | None:
    return next((p for p in load_projects(path) if p.slack_channel_id == channel_id), None)


def create_project(owner_id: str, values: dict[str, object], path: Path | None = None) -> Project:
    path = _path(path)
    cleaned = _clean(values, partial=False)
    now = datetime.now(UTC).isoformat()
    with _lock:
        projects = load_projects(path)
        _check_unique(projects, cleaned, None)
        project = Project(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            created_at=now,
            updated_at=now,
            description=cleaned.pop("description", ""),
            **cleaned,
        )
        _write([*projects, project], path)
    log.info("created project %s (%s)", project.id, project.name)
    return project


def update_project(project_id: str, values: dict[str, object], path: Path | None = None) -> Project:
    path = _path(path)
    cleaned = _clean(values, partial=True)
    with _lock:
        projects = load_projects(path)
        for index, project in enumerate(projects):
            if project.id == project_id:
                _check_unique(projects, cleaned, project_id)
                projects[index] = replace(
                    project, **cleaned, updated_at=datetime.now(UTC).isoformat()
                )
                _write(projects, path)
                return projects[index]
    raise KeyError(project_id)


def delete_project(project_id: str, path: Path | None = None) -> None:
    path = _path(path)
    with _lock:
        projects = load_projects(path)
        remaining = [p for p in projects if p.id != project_id]
        if len(remaining) == len(projects):
            raise KeyError(project_id)
        _write(remaining, path)
    log.info("deleted project %s", project_id)


def for_run(run) -> Project | None:
    """The project a run belongs to, or None. Never raises: a run outlives a bad file."""
    project_id = getattr(run, "project_id", None)
    if not project_id:
        return None
    try:
        return get_project(project_id)
    except ProjectsFileError:
        log.exception("could not read projects.json for run %s", getattr(run, "id", "?"))
        return None
