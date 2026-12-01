"""GitHub — create a repository and commit the generated prototype into it.

Files are committed through the Git Data API (blob, tree, commit, ref) rather
than one Contents API call per file. That is four requests plus one per file
instead of one commit per file, and more importantly it produces a **single
commit** containing the whole prototype, which is what the history should show:
one generation, one commit.

The repository is created with GitHub's initial commit (``auto_init``) because
the Git Data API refuses to write blobs into a repository with no commits at all
(409 "Git Repository is empty"). The prototype commit is then built on top of
it with a full tree, so it replaces that placeholder README entirely.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import uuid

import httpx

from app.config import settings
from app.integrations.http import request_json
from app.orchestrator.base import StageFailed

log = logging.getLogger(__name__)

API = "https://api.github.com"
BRANCH = "main"
#: Regular file, non-executable. GitHub rejects a tree entry without a mode.
BLOB_MODE = "100644"


def slugify(title: str, *, suffix: str = "") -> str:
    """A repository name GitHub will accept, derived from the run title."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-").lower()
    slug = re.sub(r"-{2,}", "-", slug) or "prototype"
    slug = slug[:80].strip("-")
    return f"{slug}-{suffix}" if suffix else slug


class GitHubClient:
    def __init__(self, *, token: str | None = None, owner: str | None = None) -> None:
        self.token = token if token is not None else settings.github_token
        self.owner = owner if owner is not None else settings.github_owner

    def _headers(self) -> dict[str, str]:
        if not self.token or not self.owner:
            raise StageFailed(
                "GitHub is not configured. Set GITHUB_TOKEN (fine-grained, with "
                "Administration and Contents read/write) and GITHUB_OWNER in .env, "
                "then run `make check`.",
                retryable=False,
            )
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def publish(
        self, *, repo_name: str, description: str, files: dict[str, str], message: str
    ) -> tuple[str, str]:
        """Create the repo, commit ``files`` to it, and return (name, html_url)."""
        async with httpx.AsyncClient(headers=self._headers(), timeout=60) as client:
            repo = await self._create_repo(client, repo_name, description)
            name, html_url = repo["name"], repo["html_url"]
            branch = repo.get("default_branch") or BRANCH

            base = f"{API}/repos/{self.owner}/{name}"
            head = await self._initial_commit(client, base, branch)
            tree = []
            for path, contents in files.items():
                blob = await request_json(
                    client,
                    "POST",
                    f"{base}/git/blobs",
                    service="GitHub",
                    json={
                        "content": base64.b64encode(contents.encode()).decode(),
                        "encoding": "base64",
                    },
                )
                tree.append({"path": path, "mode": BLOB_MODE, "type": "blob", "sha": blob["sha"]})

            created_tree = await request_json(
                client, "POST", f"{base}/git/trees", service="GitHub", json={"tree": tree}
            )
            commit = await request_json(
                client,
                "POST",
                f"{base}/git/commits",
                service="GitHub",
                json={"message": message, "tree": created_tree["sha"], "parents": [head]},
            )
            await request_json(
                client,
                "PATCH",
                f"{base}/git/refs/heads/{branch}",
                service="GitHub",
                json={"sha": commit["sha"]},
            )

        log.info("committed %d files to %s", len(files), html_url)
        return name, html_url

    async def publish_to_repo(
        self, *, repo: str, files: dict[str, str], message: str, folder: str = "prototype"
    ) -> tuple[str, str]:
        """Commit ``files`` under ``folder/`` in an existing repo, the project's own.

        Unlike :meth:`publish`, the commit is built on the repository's current
        tree, so everything already in it is kept; only ``folder/`` is
        replaced. Returns (repo name, link to the folder).
        """
        async with httpx.AsyncClient(headers=self._headers(), timeout=60) as client:
            base = f"{API}/repos/{repo}"
            try:
                info = await request_json(client, "GET", base, service="GitHub")
            except StageFailed as exc:
                raise StageFailed(
                    f"GitHub could not open the project's repository {repo} ({exc}). Check "
                    "that it exists and that GITHUB_TOKEN has Contents: Read and write on it.",
                    retryable=False,
                ) from exc
            branch = info.get("default_branch") or BRANCH
            head = await self._head_or_init(client, base, branch)
            parent = await request_json(
                client, "GET", f"{base}/git/commits/{head}", service="GitHub"
            )

            # Remove what an earlier generation left in the folder, then add the new files.
            old = await request_json(
                client,
                "GET",
                f"{base}/git/trees/{parent['tree']['sha']}",
                service="GitHub",
                params={"recursive": "1"},
            )
            prefix = f"{folder}/"
            new_paths = {f"{prefix}{path}" for path in files}
            tree: list[dict] = [
                {"path": item["path"], "mode": item["mode"], "type": "blob", "sha": None}
                for item in old.get("tree", [])
                if item.get("type") == "blob"
                and item["path"].startswith(prefix)
                and item["path"] not in new_paths
            ]
            for path, contents in files.items():
                blob = await request_json(
                    client,
                    "POST",
                    f"{base}/git/blobs",
                    service="GitHub",
                    json={
                        "content": base64.b64encode(contents.encode()).decode(),
                        "encoding": "base64",
                    },
                )
                tree.append(
                    {
                        "path": f"{prefix}{path}",
                        "mode": BLOB_MODE,
                        "type": "blob",
                        "sha": blob["sha"],
                    }
                )

            created_tree = await request_json(
                client,
                "POST",
                f"{base}/git/trees",
                service="GitHub",
                json={"base_tree": parent["tree"]["sha"], "tree": tree},
            )
            commit = await request_json(
                client,
                "POST",
                f"{base}/git/commits",
                service="GitHub",
                json={"message": message, "tree": created_tree["sha"], "parents": [head]},
            )
            await request_json(
                client,
                "PATCH",
                f"{base}/git/refs/heads/{branch}",
                service="GitHub",
                json={"sha": commit["sha"]},
            )

        url = f"{info['html_url']}/tree/{branch}/{folder}"
        log.info("committed %d files to %s", len(files), url)
        return info["name"], url

    async def _head_or_init(self, client: httpx.AsyncClient, base: str, branch: str) -> str:
        """The branch's head commit. An empty repository gets a first commit, a README.

        The Git Data API cannot write into a repository with no commits (409),
        but the Contents API can, so it makes the first one.
        """
        response = await client.get(f"{base}/git/ref/heads/{branch}")
        if response.status_code == 200:
            return response.json()["object"]["sha"]
        if response.status_code not in (404, 409):
            raise StageFailed(f"GitHub answered {response.status_code} reading {branch}.")
        await request_json(
            client,
            "PUT",
            f"{base}/contents/README.md",
            service="GitHub",
            json={
                "message": "Initial commit",
                "content": base64.b64encode(b"# Project repository\n").decode(),
                "branch": branch,
            },
        )
        return await self._initial_commit(client, base, branch)

    async def _initial_commit(self, client: httpx.AsyncClient, base: str, branch: str) -> str:
        """The sha of the auto_init commit.

        GitHub creates it asynchronously, so for a moment after the repository
        exists the branch can still be missing. Wait briefly rather than fail.
        """
        for attempt in range(6):
            response = await client.get(f"{base}/git/ref/heads/{branch}")
            if response.status_code == 200:
                return response.json()["object"]["sha"]
            await asyncio.sleep(1 + attempt)
        raise StageFailed(
            f"GitHub created the repository but its {branch} branch never appeared "
            f"(last status {response.status_code}). Re-run the PROTOTYPE stage."
        )

    async def _create_repo(self, client: httpx.AsyncClient, name: str, description: str) -> dict:
        """Create the repository, retrying once under a new name if it exists.

        Name collisions are expected rather than exceptional: re-running
        PROTOTYPE for the same run asks for the same slug a second time.
        """
        payload = {
            "name": name,
            "description": description[:350],
            "private": False,
            # The Git Data API cannot write into a repository with no commits.
            "auto_init": True,
            "has_issues": False,
            "has_wiki": False,
        }
        try:
            return await request_json(
                client, "POST", f"{API}/user/repos", service="GitHub", json=payload
            )
        except StageFailed as exc:
            if "not accessible by personal access token" in str(exc):
                # GitHub's own wording does not say which setting is wrong.
                raise StageFailed(
                    "GitHub refused to create the prototype repository. The token "
                    "needs Repository access: All repositories, and permissions "
                    "Administration + Contents: Read and write. Edit it at "
                    "https://github.com/settings/personal-access-tokens, then re-run.",
                    retryable=False,
                ) from exc
            if "already exists" not in str(exc):
                raise
            payload["name"] = f"{name}-{uuid.uuid4().hex[:6]}"
            log.info("repo %s already exists; using %s", name, payload["name"])
            return await request_json(
                client, "POST", f"{API}/user/repos", service="GitHub", json=payload
            )
