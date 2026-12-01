"""Shared test setup.

The environment is fixed before the app is imported, so no test can reach the
real Slack, ClickUp, GitHub, Vercel or OpenAI accounts configured in .env.
"""

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tadbeer-tests-"))

os.environ.update(
    {
        "SLACK_BOT_TOKEN": "xoxb-test",
        "SLACK_APP_TOKEN": "xapp-test",
        "SLACK_MODE": "socket",
        "SLACK_PROGRESS_UPDATES": "false",
        "CLICKUP_ENABLED": "false",
        "MONITOR_ENABLED": "false",
        "DASHBOARD_AUTH": "false",
        "USERS_FILE": str(_TMP / "users.json"),
        "PROJECTS_FILE": str(_TMP / "projects.json"),
        "SESSION_SECRET": "test-secret",
    }
)

import pytest  # noqa: E402


@pytest.fixture
def tmp_json(tmp_path):
    """A fresh users.json / projects.json pair for one test."""
    return tmp_path / "users.json", tmp_path / "projects.json"
