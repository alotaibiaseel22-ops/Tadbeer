"""FastAPI application entrypoint.

The Slack listener (Socket Mode, or /slack/events in HTTP mode) and the ClickUp
monitor run inside this process,
started by the lifespan below. They have to: pipeline state lives in memory
(:mod:`app.store`), so a run started from Slack, and the deviations the monitor
finds, are only visible to the dashboard if all three share one process.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app import users
from app.api.auth import router as auth_router
from app.api.projects import router as projects_router
from app.api.routes import router as api_router
from app.config import settings

logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("pmfyp")


def _prepare_users_file() -> None:
    """Create users.json if missing and sync the optional admin login.

    Failures are logged, not raised: a bad users.json should lock the dashboard
    (every /api call then reports why), not stop Slack from working.
    """
    try:
        users.ensure_file()
        users.dashboard_account()
        if not users.load_users():
            log.warning("no dashboard logins yet; run `make create-user` or set DASHBOARD_PASSWORD")
    except (users.UsersFileError, OSError) as exc:
        log.error("users file problem: %s", exc)


#: Set in HTTP mode; serves POST /slack/events.
_slack_http = None


async def _start_slack():
    """Start the Slack listener. Returns the Socket Mode handler, if any, to close."""
    global _slack_http
    from app.integrations import slack

    if not slack.configured():
        log.warning("Slack credentials not set; running the dashboard API without Slack")
        return None
    try:
        if slack.http_mode():
            _slack_http = slack.http_handler()
            return None
        return await slack.connect_socket_mode()
    except Exception:  # noqa: BLE001 - a Slack outage must not take the dashboard down
        log.exception("could not connect to Slack; the dashboard API is still running")
        return None


def _start_monitor() -> asyncio.Task | None:
    """Start the background ClickUp monitor, or return None when it is switched off.

    The monitor needs all three settings: ClickUp publishing on, monitoring on,
    and an API token. Returning the task lets the lifespan cancel it on shutdown.
    """
    if not (settings.clickup_enabled and settings.monitor_enabled and settings.clickup_api_token):
        log.info("ClickUp monitor is off (needs CLICKUP_ENABLED, MONITOR_ENABLED and a token)")
        return None
    from app.orchestrator.stages.monitor import monitor_loop

    return asyncio.create_task(monitor_loop())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start Slack and the monitor before serving requests; stop them on shutdown.

    Code before ``yield`` runs once at startup, code after it once at shutdown.
    """
    log.info("pm-fyp backend starting (model=%s)", settings.llm_model)
    log.info("pipeline state is in memory only; runs are lost when this process stops")
    _prepare_users_file()

    if settings.seed_channel:
        from scripts.seed import seed_store

        seed_store(settings.seed_channel)

    slack_handler = await _start_slack()
    monitor_task = _start_monitor()
    yield
    if monitor_task is not None:
        monitor_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await monitor_task
    if slack_handler is not None:
        await slack_handler.close_async()
    log.info("pm-fyp backend stopping")


app = FastAPI(
    title="pm-fyp",
    description="Agentic AI project manager: Slack conversation to plan, ClickUp WBS, prototype",
    version="0.1.0",
    lifespan=lifespan,
)

# The dashboard normally reaches this API through Vite's /api proxy (same origin).
# CORS only matters if a page on port 3000 calls port 8000 directly.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(api_router)
app.include_router(projects_router)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness check: answers without touching Slack, ClickUp or the LLM."""
    return {"status": "ok"}


@app.post("/slack/events")
async def slack_events(request: Request) -> Response:
    """Slack's Request URL in HTTP mode: events, /pm, and the plan buttons."""
    if _slack_http is None:
        return Response("Slack HTTP mode is off (set SLACK_MODE=http)", status_code=404)
    return await _slack_http.handle(request)
