"""Application settings, loaded from the repository-root .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/config.py -> backend/app -> backend -> repo root
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- OpenAI ----------------------------------------------------------
    openai_api_key: str = ""
    # Any OpenAI-compatible endpoint works (Azure, a proxy, a local server).
    openai_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    # Model for the DESIGN stage only. Small models draw thin, generic diagrams
    # however they are prompted; one stronger call per run costs a few cents.
    # Empty: use LLM_MODEL.
    llm_design_model: str = ""
    # Rate limits are per minute, so a six-stage run can trip them. Retries
    # back off rather than failing the run.
    llm_max_retries: int = 5
    # The most output tokens LLM_MODEL accepts per call; every request is capped
    # at this. 16384 for gpt-4o-mini; raise it for a model that allows more
    # (32768 for gpt-4.1 / gpt-4.1-mini), which helps the large PROTOTYPE stage.
    llm_max_output_tokens: int = 16_384
    # "crewai": each stage is carried out by its own CrewAI agent (app/llm/crew.py).
    # "direct": the plain OpenAI call, without CrewAI — a fallback switch.
    agent_framework: str = "crewai"

    # --- Slack -----------------------------------------------------------
    slack_bot_token: str = ""
    slack_app_token: str = ""
    # "socket": the backend dials out to Slack (no public URL, needs the app token).
    # "http": Slack calls POST /slack/events at a public https URL (needs the
    # signing secret, which proves each request really came from Slack).
    slack_mode: str = "socket"
    slack_signing_secret: str = ""
    # Off: the channel gets only the plan approval card, and progress, results
    # and errors appear on the dashboard alone. On: the bot also narrates each
    # stage and posts the final recap and any failure in the channel.
    slack_progress_updates: bool = False
    # Where the dashboard is, for the links in the bot's private replies.
    dashboard_url: str = "http://localhost:3000"

    # --- ClickUp ---------------------------------------------------------
    clickup_api_token: str = ""
    # The Space project folders are created in (app.clickup.com/<team>/v/s/<id>).
    clickup_space_id: str = ""
    # Set false to build the work breakdown without publishing it to ClickUp.
    # The task graph is still produced and shown; only the push is skipped.
    # Opt-out rather than automatic, so a missing token is still reported as
    # the misconfiguration it usually is.
    clickup_enabled: bool = True
    # The monitor re-reads published ClickUp projects and logs deviations from
    # the plan. The free plan allows 100 requests a minute; minimum 30s.
    monitor_enabled: bool = True
    monitor_interval_seconds: int = 300
    # A task not yet started and due within this many days is flagged at risk.
    monitor_due_soon_days: int = 2
    # Also post new overdue / at-risk / blocked tasks to the project's Slack
    # channel. Off: alerts appear on the dashboard only (its alert bar).
    monitor_slack_alerts: bool = False
    # When a task slips, have the Schedule Recovery agent propose new due dates
    # and post them in Slack for approval. Approved dates are written to ClickUp.
    monitor_propose_schedule: bool = True

    # --- GitHub ----------------------------------------------------------
    github_token: str = ""
    github_owner: str = ""

    # --- Vercel ----------------------------------------------------------
    vercel_token: str = ""
    vercel_team_id: str = ""

    # --- Application -----------------------------------------------------
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    # Off by default: the API listens on localhost, where a password would only
    # be a password to lose. Turn it on before putting the dashboard on a domain.
    dashboard_auth: bool = False
    # Optional: creates (and keeps in sync) an "admin" login in users.json.
    # Other logins are added with `make create-user`.
    dashboard_password: str = "changeme"
    # Signs dashboard login tokens. Unset: a random per-process secret, so
    # every login ends when the backend restarts.
    session_secret: str = ""
    # Accounts: passwords as salted hashes, plus each user's profile.
    # Pipeline state is never written here.
    users_file: Path = REPO_ROOT / "users.json"
    # Projects: each links one Slack channel, one ClickUp list and one GitHub
    # repository. Kept beside users.json; pipeline runs stay in memory.
    projects_file: Path = REPO_ROOT / "projects.json"
    # Let anyone who can open the dashboard create an account. Turn off once
    # the team has signed up, especially when the dashboard is on a public link.
    allow_registration: bool = True
    # Demo convenience: load the canned conversation from scripts/seed.py into
    # this channel at startup, so `/pm start` there has something to read.
    seed_channel: str = ""
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
