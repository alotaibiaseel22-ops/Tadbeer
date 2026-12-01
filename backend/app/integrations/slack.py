"""Slack integration.

Slack is the conversation hub: it is where requirements arrive, where the agent
reports, and where a human approves or rejects what it produced. This module is
the boundary — it captures messages, handles `/pm`, and posts results. It holds
no pipeline logic of its own; that lives in the orchestrator.

Two transports, chosen by SLACK_MODE. "socket" (default): the app opens an
outbound WebSocket to Slack, so there is no public URL and no tunnel. "http":
Slack posts to /slack/events at a public https URL, verified with the signing
secret. The listeners are the same either way.

Two properties this module has to get right:

* **Capture is idempotent.** Slack redelivers events, so the same message can
  arrive twice. Messages are keyed on (channel, ts) and a duplicate is dropped
  rather than doubling up in the transcript.
* **Handlers acknowledge fast.** Slack times out a slash command in 3 seconds,
  but a pipeline run takes minutes, so commands acknowledge immediately and the
  run continues in the background.

Captured messages, runs and approvals live in the in-memory store shared with
the dashboard API (the listener runs inside the API process), so a restart
forgets them. Messages are captured live, and `/pm start` also reads the
channel's recent history, so a conversation held while the backend was down
is still seen.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp
from slack_sdk.errors import SlackApiError

from app import projects
from app.config import settings
from app.models import (
    Approval,
    ApprovalDecision,
    ArtifactKind,
    Deviation,
    DeviationKind,
    ProposalStatus,
    Run,
    RunStatus,
    ScheduleProposal,
    SlackMessage,
    Stage,
    StageKind,
    StageStatus,
)
from app.orchestrator import engine, schedule
from app.store import store

log = logging.getLogger(__name__)

#: Message subtypes that are not conversation: joins, edits, deletions, and the
#: bot's own posts. Capturing these would pollute the requirements transcript.
IGNORED_SUBTYPES = {
    "bot_message",
    "message_changed",
    "message_deleted",
    "channel_join",
    "channel_leave",
    "channel_topic",
    "channel_purpose",
    "channel_name",
    "thread_broadcast",
}

HELP = (
    "*PM Agent*\n"
    "• `/pm start` — read this conversation and start planning\n"
    "• `/pm status` — where the current run has got to\n"
    "• `/pm help` — this message\n\n"
    "Discuss what you want built, then run `/pm start`. I extract the requirements and "
    "draft a project plan, which is approved here in Slack. After that, the work "
    "breakdown, diagrams and prototype are each posted here and approved on the "
    "dashboard, and nothing moves on until it is approved."
)


def http_mode() -> bool:
    return settings.slack_mode.strip().lower() == "http"


def configured() -> bool:
    """Whether the credentials the chosen SLACK_MODE needs are all set."""
    second = settings.slack_signing_secret if http_mode() else settings.slack_app_token
    return bool(settings.slack_bot_token and second)


def build_app() -> AsyncApp:
    if not configured():
        raise RuntimeError(
            "SLACK_BOT_TOKEN and SLACK_SIGNING_SECRET must both be set. Run `make check`."
            if http_mode()
            else "SLACK_BOT_TOKEN and SLACK_APP_TOKEN must both be set. Run `make check`."
        )
    if http_mode():
        return AsyncApp(
            token=settings.slack_bot_token, signing_secret=settings.slack_signing_secret
        )
    return AsyncApp(token=settings.slack_bot_token)


app = build_app() if configured() else None

#: The workspace the bot is installed in, as a web-client link. Looked up once
#: with auth.test; the generic https://app.slack.com/client would otherwise ask
#: every dashboard user which workspace they mean.
_WORKSPACE_URL: str | None = None
GENERIC_SLACK_URL = "https://app.slack.com/client"


async def workspace_url() -> str:
    """``https://app.slack.com/client/<team id>``, or the generic link if unknown.

    Append ``/<channel id>`` to open a channel directly.
    """
    global _WORKSPACE_URL
    if _WORKSPACE_URL is None and app is not None:
        try:
            info = await app.client.auth_test()
            team_id = info.get("team_id")
            if team_id:
                _WORKSPACE_URL = f"{GENERIC_SLACK_URL}/{team_id}"
        except Exception:  # noqa: BLE001 - a link must never break the dashboard
            log.warning("could not look up the Slack workspace", exc_info=True)
    return _WORKSPACE_URL or GENERIC_SLACK_URL


#: user id -> display name. Resolved lazily; Slack rate-limits users.info and
#: the same handful of people speak throughout a conversation.
_NAME_CACHE: dict[str, str] = {}


async def resolve_user_name(client, user_id: str | None) -> str | None:
    """A human-readable name for a Slack user id.

    Names matter to the pipeline: the transcript reads as people talking, which
    is what lets the model work out who wants what.
    """
    if not user_id:
        return None
    if user_id in _NAME_CACHE:
        return _NAME_CACHE[user_id]
    try:
        response = await client.users_info(user=user_id)
        profile = response["user"]
        name = (
            profile.get("profile", {}).get("display_name")
            or profile.get("profile", {}).get("real_name")
            or profile.get("name")
            or user_id
        )
    except SlackApiError as exc:
        # Not fatal: the user id still identifies the speaker.
        log.warning("could not resolve user %s: %s", user_id, exc)
        name = user_id
    _NAME_CACHE[user_id] = name
    return name


#: How far back /pm start reads a channel with no completed project in it.
HISTORY_DAYS = 30
#: Upper bound on messages read back, so a busy channel cannot stall a start.
HISTORY_LIMIT = 500


async def backfill_history(client, channel: str) -> int:
    """Read the channel's recent history from Slack into the store.

    Live capture only sees messages sent while the backend is running, and a
    restart forgets them, so a conversation held while it was down would be
    invisible. Reading history at /pm start closes that gap; duplicates of
    live-captured messages are dropped by the store.

    Reads from the start of the last completed project in this channel, so a
    channel reused for a second project does not drag in the first one's
    discussion; otherwise the last HISTORY_DAYS days. Returns how many new
    messages were stored.
    """
    finished = [
        run
        for run in store.list_runs()
        if run.slack_channel_id == channel and run.status == RunStatus.COMPLETE
    ]
    if finished:
        oldest = max(run.created_at for run in finished).timestamp()
    else:
        oldest = time.time() - HISTORY_DAYS * 86400

    added = read = 0
    cursor = None
    try:
        while read < HISTORY_LIMIT:
            page = await client.conversations_history(
                channel=channel, oldest=f"{oldest:.6f}", limit=200, cursor=cursor
            )
            for message in page.get("messages", []):
                read += 1
                event = {**message, "channel": channel}
                added += await capture_message(event, client)
                if message.get("reply_count") and not message.get("bot_id"):
                    added += await _backfill_thread(client, channel, message["ts"])
            cursor = (page.get("response_metadata") or {}).get("next_cursor")
            if not page.get("has_more") or not cursor:
                break
    except SlackApiError as exc:
        error = (exc.response or {}).get("error") if hasattr(exc, "response") else None
        if error in ("not_in_channel", "channel_not_found"):
            raise NotInChannel(channel) from exc
        # Live-captured messages still work; say why history did not.
        log.warning("could not read history of %s (%s); using live messages only", channel, error)
    if added:
        log.info("read %d earlier message(s) from %s", added, channel)
    return added


async def _backfill_thread(client, channel: str, thread_ts: str) -> int:
    """The replies in one thread; the parent is already stored."""
    try:
        page = await client.conversations_replies(channel=channel, ts=thread_ts, limit=200)
    except SlackApiError as exc:
        log.warning("could not read thread %s in %s: %s", thread_ts, channel, exc)
        return 0
    added = 0
    for reply in page.get("messages", [])[1:]:
        added += await capture_message({**reply, "channel": channel}, client)
    return added


async def capture_message(event: dict, client) -> bool:
    """Store one Slack message. Returns False if it was ignored or a duplicate."""
    if event.get("subtype") in IGNORED_SUBTYPES or event.get("bot_id"):
        return False

    text = (event.get("text") or "").strip()
    if not text:
        return False

    name = await resolve_user_name(client, event.get("user"))

    # Slack redelivers events; (channel, ts) is unique, so a False here is the
    # same message arriving twice rather than an error.
    return store.add_message(
        SlackMessage(
            channel_id=event["channel"],
            ts=event["ts"],
            thread_ts=event.get("thread_ts"),
            user_id=event.get("user"),
            user_name=name,
            text=text,
            is_bot=False,
        )
    )


class NotInChannel(RuntimeError):
    """The bot is not a member of the channel, so it cannot post there."""


async def post(client, channel: str, text: str, thread_ts: str | None = None) -> None:
    """Post to a channel.

    Raises :class:`NotInChannel` rather than logging it, because that failure
    has a fix the user can apply and they will never read the log.
    """
    try:
        await client.chat_postMessage(channel=channel, text=text, thread_ts=thread_ts)
    except SlackApiError as exc:
        error = (exc.response or {}).get("error") if hasattr(exc, "response") else None
        if error in ("not_in_channel", "channel_not_found"):
            raise NotInChannel(channel) from exc
        log.error("could not post to %s: %s", channel, exc)


async def post_blocks(
    client, channel: str, text: str, blocks: list[dict], thread_ts: str | None = None
) -> dict:
    """Post an interactive Block Kit message, preserving the membership diagnosis."""
    try:
        return await client.chat_postMessage(
            channel=channel, text=text, blocks=blocks, thread_ts=thread_ts
        )
    except SlackApiError as exc:
        error = (exc.response or {}).get("error") if hasattr(exc, "response") else None
        if error in ("not_in_channel", "channel_not_found"):
            raise NotInChannel(channel) from exc
        raise


INVITE_ME = (
    ":wave: I am not in this channel yet, so I cannot read the conversation or reply in it.\n\n"
    "Type `/invite @` here and pick me from the list, then run `/pm start` again."
)

NOTHING_TO_READ = (
    ":thinking_face: I could not find any conversation in this channel from the last "
    f"{HISTORY_DAYS} days.\n\n"
    "Discuss what you want built here, then run `/pm start` again. If there is a "
    "conversation, the app may be missing the `channels:history` permission "
    "(`groups:history` for a private channel): add it under OAuth & Permissions and "
    "reinstall the app."
)


def explain_failure(exc: Exception) -> str:
    """Turn an exception into something the person in Slack can act on.

    The infrastructure failures all look the same from Slack — a command that
    never answers — so name the likely cause and the command that fixes it.
    """
    text = str(exc)

    if "no quota or credit" in text:
        return (
            ":x: The OpenAI account has no credit left.\n"
            "Add billing to the account behind `OPENAI_API_KEY`, then try again."
        )
    if "rate limit" in text.lower():
        return (
            ":x: The model's rate limit is used up for now.\n"
            "Wait a minute for the window to reset, then try again."
        )
    if "(network)" in text:
        return (
            ":x: I could not reach the model — the connection kept dropping.\n"
            "This is usually the network rather than the run. Try `/pm start` again."
        )
    if "OPENAI_API_KEY" in text:
        return ":x: The model API key is missing or was rejected. Check `OPENAI_API_KEY`."

    return f":x: Something went wrong.\n```{type(exc).__name__}: {text[:400]}```"


async def active_run(channel_id: str, thread_ts: str | None) -> Run | None:
    """The most recent run for this conversation, if any."""
    return store.latest_run_for(channel_id, thread_ts)


#: What each stage is doing, posted as it finishes. A full run takes minutes,
#: and silence in the channel is indistinguishable from a crash.
STAGE_DONE = {
    StageKind.INGEST: ":mag: Read the conversation and extracted the requirements.",
    StageKind.PLAN: ":clipboard: Drafted the project plan.",
    StageKind.WBS: ":card_index_dividers: Built the work breakdown and pushed it to ClickUp.",
    StageKind.DESIGN: ":triangular_ruler: Produced the system design diagrams.",
    StageKind.PROTOTYPE: ":rocket: Generated the prototype, committed it, and deployed it.",
    StageKind.DONE: ":checkered_flag: Finished.",
}


def dashboard_link(run: Run | None = None) -> str:
    base = settings.dashboard_url.rstrip("/")
    return f"{base}/projects/{run.id}" if run is not None else f"{base}/dashboard"


async def announce(client, channel: str, text: str, thread_ts: str | None = None) -> None:
    """Post a progress update to the channel, if updates are switched on.

    By default the channel carries only the plan approval card; everything
    else is on the dashboard (SLACK_PROGRESS_UPDATES).
    """
    if settings.slack_progress_updates:
        await post(client, channel, text, thread_ts)


def _progress_reporter(client, channel: str, thread_ts: str | None):
    """An engine observer that narrates each completed stage into the channel."""

    async def report(run: Run, stage: Stage) -> None:
        if not settings.slack_progress_updates:
            return
        if stage.status == StageStatus.FAILED:
            return  # the failure itself is reported once, by the caller
        note = STAGE_DONE.get(stage.kind)
        if note and stage.status == StageStatus.COMPLETE:
            await post(client, channel, note, thread_ts)

    return report


async def _revise_stage(
    run_id: uuid.UUID,
    kind: StageKind,
    channel: str,
    thread_ts: str | None,
    feedback: str,
    client,
) -> None:
    """Re-run a stage with the reviewer's feedback and post the revision for review."""
    try:
        run = await engine.request_changes(
            run_id,
            kind,
            feedback,
            on_stage=_progress_reporter(client, channel, thread_ts),
        )
        if awaiting_stage(run) is not None:
            await post_approval_card(client, channel, run, thread_ts)
            return
        message = describe(run)
    except Exception as exc:  # noqa: BLE001 - the user must hear about any failure
        # The failure is recorded on the run, which the dashboard shows.
        log.exception("revising %s for run %s failed", kind, run_id)
        message = explain_failure(exc)

    await announce(client, channel, message, thread_ts)


async def run_pipeline(run_id: uuid.UUID, channel: str, thread_ts: str | None, client) -> None:
    """Drive a run to its next stopping point, reporting progress in Slack.

    Runs detached from the command handler, which has already acknowledged —
    a pipeline takes minutes and Slack gives a slash command three seconds.
    """
    try:
        run = await engine.advance(run_id, on_stage=_progress_reporter(client, channel, thread_ts))
        if awaiting_stage(run) is not None:
            await post_approval_card(client, channel, run, thread_ts)
            return
        message = describe(run)
    except Exception as exc:  # noqa: BLE001 - the user must hear about any failure
        # The failure is recorded on the run, which the dashboard shows.
        log.exception("run %s failed", run_id)
        message = explain_failure(exc)

    await announce(client, channel, message, thread_ts)


async def rerun_with_slack(run_id: uuid.UUID, stage: StageKind, feedback: str | None) -> None:
    """Redo ``stage`` with feedback from the dashboard, keeping the channel in step.

    Every redone stage ends at its approval gate again, so its review card is
    posted here: with buttons for the plan, which is approved in Slack, and with
    a link to the dashboard for every other output.
    """
    run = await engine.load_run(run_id)
    channel = run.slack_channel_id if run is not None else None
    client = app.client if app is not None and channel else None
    thread_ts = run.slack_thread_ts if run is not None else None

    try:
        run = await engine.rerun_stage(
            run_id,
            stage,
            feedback=feedback,
            on_stage=_progress_reporter(client, channel, thread_ts) if client else None,
        )
    except Exception as exc:  # noqa: BLE001 - the run must not stay claimed forever
        log.exception("re-running %s on run %s failed", stage, run_id)
        failed = await engine.load_run(run_id)
        if failed is not None and failed.status in (RunStatus.PENDING, RunStatus.RUNNING):
            failed.status = RunStatus.FAILED
            failed.error = f"{stage}: {exc}"
        if client:
            await announce(client, channel, explain_failure(exc), thread_ts)
        return

    if client is None:
        return
    try:
        if awaiting_stage(run) is not None:
            await post_approval_card(client, channel, run, thread_ts)
        else:
            await announce(client, channel, describe(run), thread_ts)
    except Exception:  # noqa: BLE001 - the run itself succeeded; Slack is a courtesy
        log.exception("could not report the re-run of %s on run %s to Slack", stage, run_id)


async def continue_after_dashboard_approval(run_id: uuid.UUID, stage: StageKind, user: str) -> None:
    """Carry a run on after a stage was approved on the dashboard.

    The decision is posted in the channel, so the team sees it where they
    talk, and the next output's review card is posted there as usual.
    """
    run = await engine.load_run(run_id)
    channel = run.slack_channel_id if run is not None else None
    client = app.client if app is not None and channel else None
    thread_ts = run.slack_thread_ts if run is not None else None

    if client is not None and run is not None:
        try:
            await post(
                client,
                channel,
                f":white_check_mark: *{run.title}*: {REVIEW_NAME[stage].lower()} approved "
                f"by {user} on the dashboard.",
                thread_ts,
            )
        except Exception:  # noqa: BLE001 - the approval holds whether or not Slack hears
            log.warning("could not announce the approval of %s on run %s", stage, run_id)

    if client is not None:
        await run_pipeline(run_id, channel, thread_ts, client)
        return
    try:
        await engine.advance(run_id)
    except Exception as exc:  # noqa: BLE001 - the run must not stay claimed forever
        log.exception("continuing run %s after %s failed", run_id, stage)
        failed = await engine.load_run(run_id)
        if failed is not None and failed.status in (RunStatus.PENDING, RunStatus.RUNNING):
            failed.status = RunStatus.FAILED
            failed.error = f"{stage}: {exc}"


def awaiting_stage(run: Run) -> Stage | None:
    """The stage waiting for a human decision, if any. At most one ever is."""
    return next((s for s in run.stages if s.status == StageStatus.AWAITING_APPROVAL), None)


#: What each gated stage's output is called on its review card.
REVIEW_NAME = {
    StageKind.INGEST: "Requirements",
    StageKind.PLAN: "Project plan",
    StageKind.WBS: "Work breakdown",
    StageKind.DESIGN: "System diagrams",
    StageKind.PROTOTYPE: "Prototype",
}

#: What happens after an approval, so the reviewer knows what they are agreeing to.
NEXT_STEP = {
    StageKind.INGEST: "Approving lets the agent draft the project plan.",
    StageKind.PLAN: "Approving lets the agent build the work breakdown in ClickUp.",
    StageKind.WBS: "Approving lets the agent produce the system design diagrams.",
    StageKind.DESIGN: "Approving lets the agent build and deploy the prototype.",
    StageKind.PROTOTYPE: "Approving finishes the project.",
}

#: The dashboard page where each dashboard-approved output is reviewed.
REVIEW_PAGE = {
    StageKind.INGEST: "requirements",
    StageKind.WBS: "wbs",
    StageKind.DESIGN: "diagrams",
    StageKind.PROTOTYPE: "",
}


def review_link(run: Run, kind: StageKind) -> str:
    """The dashboard page where ``kind``'s output is read and approved."""
    page = REVIEW_PAGE.get(kind, "")
    return dashboard_link(run) + (f"/{page}" if page else "")


#: Slack rejects a section text over 3000 characters and a field over 2000.
_SECTION_LIMIT = 2900
_FIELD_LIMIT = 1900


def _latest(run: Run, kind: ArtifactKind) -> dict:
    """The newest version of the single artifact of ``kind``, or {}."""
    found = [artifact for artifact in run.artifacts if artifact.kind == kind]
    if not found:
        return {}
    latest = max(found, key=lambda artifact: (artifact.version, artifact.created_at))
    return latest.data or {}


def _latest_diagrams(run: Run) -> list[dict]:
    """The newest version of each diagram; a revised DESIGN adds versions."""
    newest: dict[str, object] = {}
    for artifact in run.artifacts:
        if artifact.kind != ArtifactKind.DIAGRAM:
            continue
        key = (artifact.data or {}).get("kind") or artifact.name
        current = newest.get(key)
        if current is None or (artifact.version, artifact.created_at) > (
            current.version,
            current.created_at,
        ):
            newest[key] = artifact
    return [artifact.data or {"title": artifact.name} for artifact in newest.values()]


def _bullets(lines: list[str], limit: int, empty: str) -> str:
    shown = lines[:limit]
    if len(lines) > limit:
        shown.append(f"_…and {len(lines) - limit} more on the dashboard_")
    return "\n".join(shown) or empty


def _section(text: str) -> dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text[:_SECTION_LIMIT] or " "}}


def _fields(*texts: str) -> dict:
    return {
        "type": "section",
        "fields": [{"type": "mrkdwn", "text": text[:_FIELD_LIMIT]} for text in texts],
    }


def _link(url: str | None, label: str) -> str | None:
    return f"<{url}|{label}>" if url else None


def _review_body(run: Run, kind: StageKind) -> tuple[list[dict], str]:
    """The card's content blocks and its context line, for one stage's output."""
    if kind == StageKind.INGEST:
        data = _latest(run, ArtifactKind.REQUIREMENTS)
        features = data.get("features", [])
        must = sum(1 for f in features if str(f.get("priority", "")).upper() == "MUST")
        feature_lines = [
            f"• *{f.get('title', 'Feature')}* ({f.get('priority', '?')})" for f in features
        ]
        other = [
            f"• {len(data.get('non_functional', []))} non-functional requirement(s)",
            f"• {len(data.get('constraints', []))} constraint(s)",
            f"• {len(data.get('out_of_scope', []))} out-of-scope item(s)",
            f"• {len(data.get('open_questions', []))} open question(s)",
        ]
        blocks = [
            _section(f"*{data.get('project_name', run.title)}*\n{data.get('goal', '')}"),
            _fields(
                "*Functional requirements*\n" + _bullets(feature_lines, 8, "None found"),
                "*Also extracted*\n" + "\n".join(other),
            ),
        ]
        return blocks, f"{len(features)} feature(s), {must} MUST"

    if kind == StageKind.PLAN:
        plan = _latest(run, ArtifactKind.PLAN)
        phase_lines = [
            f"• *{p.get('name', 'Phase')}* — {p.get('estimated_duration_days', '?')} days"
            for p in plan.get("phases", [])
        ]
        risk_lines = [f"• {r.get('title', 'Risk')}" for r in plan.get("risks", [])]
        context = f"Estimate: *{plan.get('estimated_total_days', '?')} working days*"
        if plan.get("open_questions"):
            context += f" · {len(plan['open_questions'])} open question(s)"
        blocks = [
            _section(plan.get("executive_summary", "")),
            _fields(
                "*Delivery phases*\n" + _bullets(phase_lines, 6, "Not specified"),
                "*Key risks*\n" + _bullets(risk_lines, 4, "None identified"),
            ),
        ]
        return blocks, context

    if kind == StageKind.WBS:
        wbs = _latest(run, ArtifactKind.WBS)
        tasks = wbs.get("tasks", [])
        task_lines = [
            f"• *{t.get('name', 'Task')}* — {t.get('estimate_days', '?')} day(s)" for t in tasks
        ]
        dependencies = sum(len(t.get("depends_on", [])) for t in tasks)
        days = sum(int(t.get("estimate_days") or 0) for t in tasks)
        where = _link(run.clickup_url, "Open it in ClickUp") or "_Not published to ClickUp._"
        blocks = [
            _section(f"{wbs.get('project_summary', '')}\n{where}"),
            _section("*Tasks*\n" + _bullets(task_lines, 10, "No tasks")),
        ]
        return blocks, f"{len(tasks)} task(s) · {dependencies} dependencies · {days} task-days"

    if kind == StageKind.DESIGN:
        diagrams = _latest_diagrams(run)
        lines = [
            f"• *{d.get('title', 'Diagram')}* ({str(d.get('kind', '')).replace('_', ' ').lower()})"
            for d in diagrams
        ]
        diagrams_link = f"{settings.dashboard_url.rstrip('/')}/projects/{run.id}/diagrams"
        blocks = [
            _section(
                "*Diagrams*\n"
                + _bullets(lines, 8, "None")
                + f"\n<{diagrams_link}|View them on the dashboard>"
            )
        ]
        return blocks, f"{len(diagrams)} Mermaid diagram(s)"

    # PROTOTYPE
    prototype = _latest(run, ArtifactKind.PROTOTYPE_FILES)
    screens = [f"• {s.get('name') or 'Screen'}" for s in prototype.get("screens", [])]
    links = [
        link
        for link in (
            _link(run.vercel_url, "Live prototype"),
            _link(run.github_repo_url, "GitHub repository"),
        )
        if link
    ]
    blocks = [
        _section(
            f"*{prototype.get('app_name', run.title)}* — {prototype.get('tagline', '')}\n"
            + " · ".join(links)
        ),
        _section("*Screens*\n" + _bullets(screens, 10, "None")),
    ]
    return blocks, f"{len(screens)} screen(s)"


def _review_blocks(run: Run, kind: StageKind, *, buttons: bool = True) -> list[dict]:
    """A compact review card for one stage that stays below Slack's Block Kit limits."""
    name = REVIEW_NAME[kind]
    body, context = _review_body(run, kind)
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": f"{name} ready for review"}},
        *body,
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"*{run.title}* · {context} · {NEXT_STEP[kind]} · "
                    f"<{dashboard_link(run)}|dashboard>",
                }
            ],
        },
    ]
    if buttons and kind in engine.DASHBOARD_APPROVED:
        # Decided on the dashboard: the card announces the output and links to
        # the page where it is read in full and approved.
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": "open_dashboard_review",
                        "text": {"type": "plain_text", "text": "Review on the dashboard"},
                        "style": "primary",
                        "url": review_link(run, kind),
                    }
                ],
            }
        )
    elif buttons:
        value = json.dumps({"run_id": str(run.id), "stage": kind.value})
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": "stage_approve",
                        "text": {"type": "plain_text", "text": "Approve"},
                        "style": "primary",
                        "value": value,
                    },
                    {
                        "type": "button",
                        "action_id": "stage_request_changes",
                        "text": {"type": "plain_text", "text": "Request changes"},
                        "value": value,
                    },
                ],
            }
        )
    return blocks


async def post_approval_card(client, channel: str, run: Run, thread_ts: str | None) -> None:
    """Post the review card for whichever stage is waiting. Nothing if none is."""
    stage = awaiting_stage(run)
    if stage is None:
        return
    name = REVIEW_NAME.get(stage.kind, stage.kind.value)
    where = "on the dashboard" if stage.kind in engine.DASHBOARD_APPROVED else "here"
    await post_blocks(
        client,
        channel,
        f"{name} ready for review. Approve it or request changes {where}.",
        _review_blocks(run, stage.kind),
        thread_ts,
    )


# ---------------------------------------------------------------- monitoring

ALERT_ICON = {"critical": ":red_circle:", "warning": ":large_orange_circle:"}
ALERT_HEADING = {
    DeviationKind.OVERDUE: "Overdue",
    DeviationKind.DUE_SOON: "At risk",
    DeviationKind.DEPENDENCY_LATE: "Blocked",
    DeviationKind.TASK_REMOVED: "Deleted",
}
#: Slack rejects a section longer than 3000 characters; a long list is cut here.
MAX_LISTED = 10


async def post_deviation_alert(run: Run, deviations: list[Deviation]) -> None:
    """Tell the project's channel about tasks that went wrong in ClickUp."""
    if app is None or not run.slack_channel_id or not deviations:
        return
    order = {"critical": 0, "warning": 1}
    ranked = sorted(deviations, key=lambda d: order.get(d.severity, 2))
    lines = [
        f"{ALERT_ICON.get(d.severity, ':white_circle:')} *{ALERT_HEADING.get(d.kind, d.kind)}:* "
        f"{d.task_name} — {d.message}"
        for d in ranked[:MAX_LISTED]
    ]
    if len(ranked) > MAX_LISTED:
        lines.append(f"_…and {len(ranked) - MAX_LISTED} more on the dashboard._")
    text = (
        f":rotating_light: *{run.title}*: {len(deviations)} task(s) need attention in ClickUp\n"
        + "\n".join(lines)
        + f"\n<{dashboard_link(run)}|Open the project dashboard>"
    )
    await post(app.client, run.slack_channel_id, text, run.slack_thread_ts)


def _day(value) -> str:
    return f"{value:%a %d %b}" if value else "no date"


def _schedule_blocks(run: Run, proposal: ScheduleProposal, *, buttons: bool = True) -> list[dict]:
    lines = [
        f"• *{c.task_name}*: {_day(c.current_due)} → *{_day(c.new_due)}*\n   _{c.reason}_"
        for c in proposal.changes[:MAX_LISTED]
    ]
    if len(proposal.changes) > MAX_LISTED:
        lines.append(f"_…and {len(proposal.changes) - MAX_LISTED} more on the dashboard._")
    value = json.dumps({"run_id": str(run.id), "proposal_id": str(proposal.id)})
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": "Revised schedule proposed"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": proposal.summary[:2900]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)[:2900]}},
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"*{run.title}* · {len(proposal.changes)} due date(s) change in "
                    "ClickUp when approved",
                }
            ],
        },
    ]
    if buttons:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": "schedule_approve",
                        "text": {"type": "plain_text", "text": "Approve schedule"},
                        "style": "primary",
                        "value": value,
                    },
                    {
                        "type": "button",
                        "action_id": "schedule_request_changes",
                        "text": {"type": "plain_text", "text": "Request changes"},
                        "value": value,
                    },
                    {
                        "type": "button",
                        "action_id": "schedule_dismiss",
                        "text": {"type": "plain_text", "text": "Dismiss"},
                        "value": value,
                    },
                ],
            }
        )
    return blocks


async def post_schedule_proposal(run: Run, proposal: ScheduleProposal) -> None:
    """Post a revised schedule to the project's channel for approval."""
    if app is None:
        raise RuntimeError("Slack is not connected, so the schedule cannot be approved there.")
    if not run.slack_channel_id:
        raise RuntimeError("This project has no Slack channel.")
    response = await post_blocks(
        app.client,
        run.slack_channel_id,
        "A revised schedule is ready for approval.",
        _schedule_blocks(run, proposal),
        run.slack_thread_ts,
    )
    proposal.slack_message_ts = (response or {}).get("ts")


async def _close_schedule_card(
    client, channel: str, run: Run, proposal: ScheduleProposal, outcome: str
) -> None:
    """Replace the card's buttons with the decision. Best effort."""
    if not proposal.slack_message_ts:
        return
    try:
        blocks = _schedule_blocks(run, proposal, buttons=False)
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": outcome}]})
        await client.chat_update(
            channel=channel, ts=proposal.slack_message_ts, text=outcome, blocks=blocks
        )
    except Exception as exc:  # noqa: BLE001 - cosmetic; the decision already holds
        log.warning("could not update the schedule card: %s", exc)


def _proposal_from(payload: dict) -> tuple[Run, ScheduleProposal]:
    run = store.get_run(uuid.UUID(payload["run_id"]))
    if run is None:
        # Runs live in memory, so this is also what a restart looks like.
        raise ValueError("This project no longer exists (the backend may have restarted).")
    proposal = schedule.find_proposal(run, uuid.UUID(payload["proposal_id"]))
    if proposal is None:
        raise ValueError("This revised schedule no longer exists.")
    return run, proposal


def describe(run: Run) -> str:
    """A Slack-readable summary of where a run has got to."""
    done = [s for s in run.stages if s.status == StageStatus.COMPLETE]
    failed = next((s for s in run.stages if s.status == StageStatus.FAILED), None)
    waiting = next((s for s in run.stages if s.status == StageStatus.AWAITING_APPROVAL), None)

    header = f"*{run.title}*"

    if failed is not None:
        return f"{header}\n:x: Stopped at *{failed.kind}*.\n```{failed.error}```"

    if waiting is not None:
        return (
            f"{header}\n:hourglass: *{waiting.kind}* is ready for your review.\n"
            f"_{len(done)} of {len(run.stages)} stages complete._"
        )

    if run.status == RunStatus.COMPLETE:
        links = [
            f"• <{url}|{label}>"
            for label, url in (
                ("ClickUp project", run.clickup_url),
                ("GitHub repo", run.github_repo_url),
                ("Live prototype", run.vercel_url),
            )
            if url
        ]
        body = "\n".join(links) if links else "_No external artifacts were produced._"
        return f"{header}\n:white_check_mark: Finished.\n{body}"

    stage = run.current_stage or "?"
    return f"{header}\n:gear: Working on *{stage}* ({len(done)} of {len(run.stages)} done)."


def register(app: AsyncApp) -> None:
    """Attach every listener. Separate from module import so tests can drive it."""

    @app.event("message")
    async def on_message(event, client):
        captured = await capture_message(event, client)
        if captured:
            log.debug("captured message %s in %s", event.get("ts"), event.get("channel"))

    @app.event("app_mention")
    async def on_mention(event, client):
        # A mention is still conversation, so capture it, then point at /pm,
        # privately: the channel is for the people, not the bot.
        await capture_message(event, client)
        await whisper(client, event["channel"], event.get("user"), HELP)

    @app.action("stage_approve")
    async def on_stage_approve(ack, body, client):
        """The Approve button on an approval card: record it, close the card, run the next stage.

        Only the plan is approved in Slack; for any other stage (engine.DASHBOARD_APPROVED)
        the user is pointed to the dashboard instead.
        """
        # Slack requires an ack within 3 seconds or shows the user an error.
        await ack()
        payload = json.loads(body["actions"][0]["value"])
        user = body.get("user", {}).get("username") or body.get("user", {}).get("id")
        user_id = body.get("user", {}).get("id")
        channel = body["channel"]["id"]
        message_ts = body.get("message", {}).get("ts")
        try:
            # stage is None when someone already decided it (e.g. a double click,
            # or a teammate clicked first).
            run, stage = _gated_stage(payload)
            if StageKind(payload["stage"]) in engine.DASHBOARD_APPROVED:
                await whisper(client, channel, user_id, _on_dashboard(run, payload))
                return
            if stage is None:
                await whisper(client, channel, user_id, ALREADY_DECIDED)
                return
            run = await engine.mark_stage_approved(run.id, stage.kind)
            run.approvals.append(
                Approval(
                    run_id=run.id,
                    stage_id=stage.id,
                    decision=ApprovalDecision.APPROVED,
                    decided_by=user,
                    slack_message_ts=message_ts,
                )
            )
            # The card itself records the decision, and loses its buttons so
            # the output cannot be approved twice; no new message is posted.
            outcome = f":white_check_mark: Approved by {user}"
            await _close_approval_card(client, channel, message_ts, run, stage.kind, outcome)
            await announce(
                client,
                channel,
                f":white_check_mark: *{run.title}*: {REVIEW_NAME[stage.kind].lower()} approved.",
                run.slack_thread_ts,
            )
            # The next stage takes minutes. Continue in the background so the
            # button does not sit spinning while the agents work.
            asyncio.create_task(run_pipeline(run.id, channel, run.slack_thread_ts, client))
        except Exception as exc:  # noqa: BLE001
            log.exception("stage approval failed")
            await whisper(client, channel, user_id, explain_failure(exc))

    @app.action("open_dashboard_review")
    async def on_open_dashboard_review(ack):
        # A link button: Slack opens the page itself, but still expects an ack.
        await ack()

    @app.action("stage_request_changes")
    async def on_stage_request_changes(ack, body, client):
        """The Request changes button: open a modal asking what to change.

        The decision itself is recorded in :func:`on_stage_feedback` when the
        modal is submitted, so cancelling the modal changes nothing.
        """
        await ack()
        payload = json.loads(body["actions"][0]["value"])
        kind = StageKind(payload["stage"])
        if kind in engine.DASHBOARD_APPROVED:
            run = store.get_run(uuid.UUID(payload["run_id"]))
            user_id = body.get("user", {}).get("id")
            await whisper(client, body["channel"]["id"], user_id, _on_dashboard(run, payload))
            return
        # Carried into the modal so the card can be closed once feedback is sent.
        metadata = {
            **payload,
            "channel": body["channel"]["id"],
            "message_ts": body.get("message", {}).get("ts"),
        }
        await client.views_open(
            trigger_id=body["trigger_id"],
            view={
                "type": "modal",
                "callback_id": "stage_feedback",
                "private_metadata": json.dumps(metadata),
                "title": {"type": "plain_text", "text": f"Revise {REVIEW_NAME[kind].lower()}"[:24]},
                "submit": {"type": "plain_text", "text": "Send feedback"},
                "close": {"type": "plain_text", "text": "Cancel"},
                "blocks": [
                    {
                        "type": "input",
                        "block_id": "feedback_block",
                        "label": {"type": "plain_text", "text": "What should change?"},
                        "element": {
                            "type": "plain_text_input",
                            "action_id": "feedback",
                            "multiline": True,
                            "min_length": 3,
                            "placeholder": {
                                "type": "plain_text",
                                "text": FEEDBACK_EXAMPLE.get(kind, "Describe what should change."),
                            },
                        },
                    }
                ],
            },
        )

    @app.view("stage_feedback")
    async def on_stage_feedback(ack, body, client):
        """Feedback modal submitted: record "changes requested" and re-run the stage with it."""
        await ack()
        payload = json.loads(body["view"]["private_metadata"])
        feedback = body["view"]["state"]["values"]["feedback_block"]["feedback"]["value"].strip()
        user = body.get("user", {}).get("username") or body.get("user", {}).get("id")
        user_id = body.get("user", {}).get("id")
        channel = payload.get("channel")
        try:
            run, stage = _gated_stage(payload)
            channel = channel or run.slack_channel_id
            if not channel:
                raise ValueError("This project has no Slack channel.")
            if stage is None:
                await whisper(client, channel, user_id, ALREADY_DECIDED)
                return
            run.approvals.append(
                Approval(
                    run_id=run.id,
                    stage_id=stage.id,
                    decision=ApprovalDecision.CHANGES_REQUESTED,
                    feedback=feedback,
                    decided_by=user,
                    slack_message_ts=payload.get("message_ts"),
                )
            )
            await _close_approval_card(
                client,
                channel,
                payload.get("message_ts"),
                run,
                stage.kind,
                f":arrows_counterclockwise: {user} asked for changes: “{feedback[:300]}”. "
                "Revising…",
            )
            asyncio.create_task(
                _revise_stage(run.id, stage.kind, channel, run.slack_thread_ts, feedback, client)
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("stage feedback submission failed")
            if channel:
                await whisper(client, channel, user_id, explain_failure(exc))

    @app.action("schedule_approve")
    async def on_schedule_approve(ack, body, client):
        """Approve a revised schedule: write the new due dates to ClickUp.

        Partial failure is reported on the card rather than hidden, since some
        dates may already have been changed in ClickUp.
        """
        await ack()
        user = body.get("user", {}).get("username") or body.get("user", {}).get("id")
        user_id = body.get("user", {}).get("id")
        channel = body["channel"]["id"]
        try:
            run, proposal = _proposal_from(json.loads(body["actions"][0]["value"]))
            if proposal.status != ProposalStatus.PENDING:
                await whisper(client, channel, user_id, "This schedule was already decided.")
                return
            failed = await schedule.approve(run, proposal, user)
            if failed:
                outcome = (
                    f":warning: Approved by {user}, but ClickUp refused {len(failed)} update(s): "
                    + ", ".join(failed)
                )
            else:
                outcome = (
                    f":white_check_mark: Approved by {user} · {len(proposal.changes)} due "
                    f"date(s) updated in ClickUp · <{dashboard_link(run)}|dashboard>"
                )
            await _close_schedule_card(client, channel, run, proposal, outcome)
        except Exception as exc:  # noqa: BLE001
            log.exception("schedule approval failed")
            await whisper(client, channel, user_id, explain_failure(exc))

    @app.action("schedule_dismiss")
    async def on_schedule_dismiss(ack, body, client):
        """Dismiss a revised schedule without feedback; ClickUp is left untouched."""
        await ack()
        user = body.get("user", {}).get("username") or body.get("user", {}).get("id")
        user_id = body.get("user", {}).get("id")
        channel = body["channel"]["id"]
        try:
            run, proposal = _proposal_from(json.loads(body["actions"][0]["value"]))
            schedule.reject(proposal, user, None)
            await _close_schedule_card(
                client,
                channel,
                run,
                proposal,
                f":no_entry_sign: Dismissed by {user}. ClickUp was not changed.",
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("dismissing the schedule failed")
            await whisper(client, channel, user_id, explain_failure(exc))

    @app.action("schedule_request_changes")
    async def on_schedule_request_changes(ack, body, client):
        """Open a modal asking how the proposed schedule should change."""
        await ack()
        await client.views_open(
            trigger_id=body["trigger_id"],
            view={
                "type": "modal",
                "callback_id": "schedule_feedback",
                "private_metadata": json.dumps(
                    {**json.loads(body["actions"][0]["value"]), "channel": body["channel"]["id"]}
                ),
                "title": {"type": "plain_text", "text": "Revise schedule"},
                "submit": {"type": "plain_text", "text": "Send feedback"},
                "close": {"type": "plain_text", "text": "Cancel"},
                "blocks": [
                    {
                        "type": "input",
                        "block_id": "feedback_block",
                        "label": {"type": "plain_text", "text": "What should change?"},
                        "element": {
                            "type": "plain_text_input",
                            "action_id": "feedback",
                            "multiline": True,
                            "min_length": 3,
                            "placeholder": {
                                "type": "plain_text",
                                "text": "For example: keep the launch date, move testing instead.",
                            },
                        },
                    }
                ],
            },
        )

    @app.view("schedule_feedback")
    async def on_schedule_feedback(ack, body, client):
        """Reject the proposal with the given feedback and immediately draft a new one."""
        await ack()
        payload = json.loads(body["view"]["private_metadata"])
        feedback = body["view"]["state"]["values"]["feedback_block"]["feedback"]["value"].strip()
        user = body.get("user", {}).get("username") or body.get("user", {}).get("id")
        user_id = body.get("user", {}).get("id")
        channel = payload.get("channel")
        try:
            run, proposal = _proposal_from(payload)
            schedule.reject(proposal, user, feedback)
            await _close_schedule_card(
                client,
                channel or run.slack_channel_id,
                run,
                proposal,
                f":arrows_counterclockwise: {user} asked for changes: “{feedback[:300]}”. "
                "Revising…",
            )
            schedule.start_proposal(run, trigger="feedback", feedback=feedback)
        except Exception as exc:  # noqa: BLE001
            log.exception("schedule feedback failed")
            if channel:
                await whisper(client, channel, user_id, explain_failure(exc))

    @app.command("/pm")
    async def on_command(ack, command, client, respond):
        """The /pm slash command: ``start``, ``status``, ``cancel``, anything else shows help."""
        # Acknowledge inside Slack's three-second window before doing anything.
        await ack()

        action = (command.get("text") or "").strip().split(" ")[0].lower() or "help"
        channel = command["channel_id"]
        # A slash command is not itself in a thread, so runs started this way
        # read the whole channel.
        thread_ts = None

        # Replies go only to the person who typed the command (the response
        # URL is ephemeral), so the channel stays a conversation between people.
        # Every command still reports its own failure: otherwise it reaches the
        # user as Slack's generic "the app did not respond", which says nothing
        # about the cause. The listener must also survive a bad command.
        try:
            if action == "start":
                await _start(channel, thread_ts, command, client, respond)
            elif action == "status":
                await _status(channel, thread_ts, respond)
            elif action == "cancel":
                await _cancel(channel, thread_ts, respond)
            else:
                await respond(HELP)
        except NotInChannel:
            log.warning("not a member of %s", channel)
            await respond(INVITE_ME)
        except Exception as exc:  # noqa: BLE001 - the user must see what went wrong
            log.exception("/pm %s failed", action)
            await respond(explain_failure(exc))


async def _start(channel: str, thread_ts: str | None, command: dict, client, respond) -> None:
    """``/pm start``: create a run for this channel and launch the pipeline in the background.

    Refuses if a run is already active here, so one conversation never has two
    pipelines writing to the same ClickUp list and repository.
    """
    existing = await active_run(channel, thread_ts)
    if existing is not None and existing.status in (
        RunStatus.RUNNING,
        RunStatus.AWAITING_APPROVAL,
    ):
        await respond(
            f"A run is already in progress here — *{existing.title}*. "
            f"Follow it on the dashboard: {dashboard_link(existing)}\n"
            "Use `/pm cancel` to abandon it."
        )
        return

    # Messages sent while the backend was down, or before a restart, exist only
    # in Slack; fetch them before deciding there is nothing to read.
    await backfill_history(client, channel)
    message_count = len(store.messages_in(channel))

    if message_count == 0:
        # The bot only receives messages from channels it is in, so an empty
        # transcript almost always means it was never invited — say that here
        # rather than letting INGEST fail with the same diagnosis a minute later.
        # Conversely, captured messages prove the bot is a member, so the plan
        # card it posts later will be allowed.
        await respond(NOTHING_TO_READ)
        return

    # The project this channel is linked to decides where the work goes:
    # its ClickUp list and its GitHub repository.
    try:
        project = projects.find_by_channel(channel)
    except projects.ProjectsFileError:
        log.exception("could not read projects.json")
        project = None
    run = await engine.create_run(
        slack_channel_id=channel,
        slack_thread_ts=thread_ts,
        started_by=command.get("user_name") or command.get("user_id"),
        project_id=project.id if project else None,
    )
    if project is not None:
        where = (
            f"Project *{project.name}*: tasks go to its ClickUp list and the prototype to "
            f"`{project.github_repo}`.\n"
        )
    else:
        where = (
            "_This channel is not linked to a project, so a new ClickUp folder and GitHub "
            "repository will be created. To link it, create a project at "
            f"{settings.dashboard_url.rstrip('/')}/projects._\n"
        )
    await respond(
        f":mag: Reading {message_count} message(s) and extracting requirements.\n"
        + where
        + f"Follow progress on the dashboard: {dashboard_link(run)}\n"
        "The requirements go straight into a project plan, which is posted here for "
        "approval."
    )

    # Detached: the command handler must return, the pipeline takes minutes.
    asyncio.create_task(run_pipeline(run.id, channel, thread_ts, client))


async def _status(channel: str, thread_ts: str | None, respond) -> None:
    """``/pm status``: describe the latest run in this channel."""
    run = await active_run(channel, thread_ts)
    if run is None:
        await respond("No runs here yet. Use `/pm start`.")
        return
    await respond(f"{describe(run)}\n{dashboard_link(run)}")


async def _cancel(channel: str, thread_ts: str | None, respond) -> None:
    """``/pm cancel``: mark the latest run cancelled, freeing the channel for a new /pm start.

    This only changes the status flag. It does not interrupt a stage that is
    already running; it is meant for a run waiting at an approval gate.
    """
    run = await active_run(channel, thread_ts)
    if run is None:
        await respond("There is no run here to cancel.")
        return
    run.status = RunStatus.CANCELLED
    await respond(f"Cancelled *{run.title}*.")


async def whisper(client, channel: str, user_id: str | None, text: str) -> None:
    """A message only ``user_id`` sees, in the channel. Best effort."""
    if not user_id:
        return
    try:
        await client.chat_postEphemeral(channel=channel, user=user_id, text=text)
    except SlackApiError as exc:
        log.warning("could not send a private reply in %s: %s", channel, exc)


ALREADY_DECIDED = "This was already decided, or the project has moved on since."


def _on_dashboard(run: Run | None, payload: dict) -> str:
    """The reply to a Slack button for an output that is decided on the dashboard."""
    kind = StageKind(payload["stage"])
    name = REVIEW_NAME.get(kind, kind.value)
    if run is None:
        return f"The {name.lower()} is approved on the dashboard."
    return f"The {name.lower()} is approved on the dashboard: {review_link(run, kind)}"


#: Modal placeholder per stage, to show the kind of feedback that helps.
FEEDBACK_EXAMPLE = {
    StageKind.INGEST: "For example: add a waiting list for full events.",
    StageKind.PLAN: "For example: add a pilot phase.",
    StageKind.WBS: "For example: split booking into tasks of at most 3 days.",
    StageKind.DESIGN: "For example: add a Payment entity to the ERD.",
    StageKind.PROTOTYPE: "For example: add a My bookings screen.",
}


def _gated_stage(payload: dict) -> tuple[Run, Stage | None]:
    """The run a card belongs to, and its stage if that stage is still awaiting a decision."""
    run = store.get_run(uuid.UUID(payload["run_id"]))
    if run is None:
        # Runs live in memory, so this is also what a restart looks like.
        raise ValueError("This project no longer exists (the backend may have restarted).")
    kind = StageKind(payload["stage"])
    stage = next((s for s in run.stages if s.kind == kind), None)
    if stage is None or stage.status != StageStatus.AWAITING_APPROVAL:
        return run, None
    return run, stage


async def _close_approval_card(
    client, channel: str, message_ts: str | None, run: Run, kind: StageKind, outcome: str
) -> None:
    """Replace a review card's buttons with the decision. Best effort."""
    if not message_ts:
        return
    try:
        blocks = _review_blocks(run, kind, buttons=False)
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"{outcome} · <{dashboard_link(run)}|follow it on the dashboard>",
                    }
                ],
            }
        )
        await client.chat_update(channel=channel, ts=message_ts, text=outcome, blocks=blocks)
    except Exception as exc:  # noqa: BLE001 - cosmetic; the decision already holds
        log.warning("could not update the review card: %s", exc)


async def connect_socket_mode() -> AsyncSocketModeHandler:
    """Open the Socket Mode connection and return the handler without blocking.

    Called from the API's lifespan, so the listener shares the process — and
    the in-memory store — with the dashboard. The caller closes the handler
    on shutdown.
    """
    if app is None:
        raise RuntimeError("Slack tokens are not configured; run `make check`.")
    register(app)
    handler = AsyncSocketModeHandler(app, settings.slack_app_token)
    log.info("connecting to Slack over Socket Mode")
    await handler.connect_async()
    return handler


def http_handler() -> AsyncSlackRequestHandler:
    """Attach the listeners and return the handler behind POST /slack/events.

    HTTP mode: Slack calls this process at a public https URL, and Bolt checks
    each request's signature against SLACK_SIGNING_SECRET before any listener
    runs. Listeners still acknowledge first and work in the background, so the
    3-second deadline holds just as in Socket Mode.
    """
    if app is None:
        raise RuntimeError("Slack is not configured for HTTP mode; run `make check`.")
    register(app)
    log.info("Slack HTTP mode: events, commands and buttons arrive at POST /slack/events")
    return AsyncSlackRequestHandler(app)
