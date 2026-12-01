"""Check that a project's Slack channel, ClickUp list and GitHub repository are reachable.

Run when a project is created or edited, so a typo in an id is found on the
form rather than minutes into a pipeline run. Each check reads one object with
the backend's own credentials and reports what it found; none of them writes.

A service whose credentials are not configured is reported as unchecked, not
as a failure: the project can still be saved, and the dashboard says why the
link was not confirmed.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass

import httpx

from app.config import settings
from app.projects import Project


@dataclass
class LinkCheck:
    """The result of checking one link, shown next to that field on the project form."""

    service: str  # "slack" | "clickup" | "github"
    #: "ok", "failed" (wrong id or no access), or "unchecked" (not configured / unreachable).
    status: str
    detail: str
    #: A display name for what was found: "#design-team", "Sprint backlog", "sara/demo".
    name: str | None = None
    url: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


async def check_slack(channel_id: str) -> LinkCheck:
    """Confirm the channel exists and the bot is a member (it must be, to read messages)."""
    # Imported here: the Slack module builds the bot app at import time.
    from app.integrations import slack

    if slack.app is None:
        return LinkCheck("slack", "unchecked", "Slack is not configured on the backend.")
    try:
        info = await slack.app.client.conversations_info(channel=channel_id)
    except Exception as exc:  # noqa: BLE001 - reported to the user, never raised
        # Slack's error code (e.g. "channel_not_found") is in exc.response["error"];
        # this reads it safely even when the exception has no response at all.
        error = getattr(getattr(exc, "response", None), "get", lambda _k: None)("error")
        if error == "channel_not_found":
            return LinkCheck(
                "slack",
                "failed",
                "Slack has no channel with that ID that the bot can see. For a private "
                "channel, invite the bot first (/invite @Tadbeer).",
            )
        if error == "missing_scope":
            return LinkCheck(
                "slack",
                "unchecked",
                "The Slack app lacks the channels:read scope, so the channel was not checked.",
            )
        return LinkCheck("slack", "unchecked", f"Could not check the channel: {error or exc}")
    channel = info.get("channel") or {}
    name = f"#{channel.get('name')}" if channel.get("name") else channel_id
    url = f"{await slack.workspace_url()}/{channel_id}"
    if not channel.get("is_member"):
        return LinkCheck(
            "slack",
            "failed",
            f"The bot is not in {name}. Open the channel and type /invite @, then pick the bot.",
            name,
            url,
        )
    return LinkCheck("slack", "ok", f"The bot is in {name}.", name, url)


async def check_clickup(list_id: str) -> LinkCheck:
    """Confirm the backend's ClickUp token can open the list the WBS will be published to."""
    if not settings.clickup_api_token:
        return LinkCheck("clickup", "unchecked", "ClickUp is not configured on the backend.")
    try:
        async with httpx.AsyncClient(
            base_url="https://api.clickup.com/api/v2",
            headers={"Authorization": settings.clickup_api_token},
            timeout=15,
        ) as client:
            response = await client.get(f"/list/{list_id}")
            # A list's web link needs its workspace id, which the list itself omits.
            teams = await client.get("/team") if response.is_success else None
    except httpx.HTTPError as exc:
        return LinkCheck("clickup", "unchecked", f"Could not reach ClickUp: {exc}")
    if response.status_code in (400, 401, 403, 404):
        return LinkCheck(
            "clickup",
            "failed",
            "ClickUp has no list with that ID that the backend's token can open.",
        )
    if response.is_error:
        return LinkCheck("clickup", "unchecked", f"ClickUp answered {response.status_code}.")
    body = response.json()
    name = body.get("name") or list_id
    space = (body.get("space") or {}).get("name")
    where = f" in {space}" if space else ""
    team_ids = (
        [t.get("id") for t in (teams.json().get("teams") or [])]
        if teams is not None and teams.is_success
        else []
    )
    # With several workspaces we cannot tell which one owns the list, so no link.
    url = f"https://app.clickup.com/{team_ids[0]}/v/li/{list_id}" if len(team_ids) == 1 else None
    return LinkCheck("clickup", "ok", f"Found the list “{name}”{where}.", name, url)


async def check_github(repo: str) -> LinkCheck:
    """Confirm the token can push to ``owner/name``, where the prototype is committed."""
    if not settings.github_token:
        return LinkCheck("github", "unchecked", "GitHub is not configured on the backend.")
    try:
        async with httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {settings.github_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=15,
        ) as client:
            response = await client.get(f"https://api.github.com/repos/{repo}")
    except httpx.HTTPError as exc:
        return LinkCheck("github", "unchecked", f"Could not reach GitHub: {exc}")
    if response.status_code in (401, 403, 404):
        return LinkCheck(
            "github",
            "failed",
            f"GitHub has no repository {repo} that the backend's token can open. Give the "
            "token access to it (Contents: Read and write).",
        )
    if response.is_error:
        return LinkCheck("github", "unchecked", f"GitHub answered {response.status_code}.")
    body = response.json()
    url = body.get("html_url")
    if not (body.get("permissions") or {}).get("push", True):
        return LinkCheck(
            "github",
            "failed",
            f"The backend's token can read {repo} but not push to it.",
            repo,
            url,
        )
    return LinkCheck("github", "ok", f"The backend can commit to {repo}.", repo, url)


async def check_project(project: Project) -> list[LinkCheck]:
    """Run all three checks concurrently, so saving waits for the slowest, not the sum."""
    return list(
        await asyncio.gather(
            check_slack(project.slack_channel_id),
            check_clickup(project.clickup_list_id),
            check_github(project.github_repo),
        )
    )
