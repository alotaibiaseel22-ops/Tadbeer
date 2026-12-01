"""Unit tests: project link parsing, uniqueness and the JSON store (FR-2, FR-13.1, NFR-3)."""

import json

import pytest

from app import jsonstore, projects


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("C0123ABCD45", "C0123ABCD45"),
        ("https://acme.slack.com/archives/C0123ABCD45", "C0123ABCD45"),
        ("https://app.slack.com/client/T0AAAAAAA/C0123ABCD45", "C0123ABCD45"),
    ],
)
def test_parse_slack_channel(value, expected):
    assert projects.parse_slack_channel(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("901234567", "901234567"),
        ("https://app.clickup.com/9012/v/li/901234567", "901234567"),
        ("https://app.clickup.com/9012/v/l/6-901234567-1", "901234567"),
    ],
)
def test_parse_clickup_list(value, expected):
    assert projects.parse_clickup_list(value) == expected


@pytest.mark.parametrize(
    "value",
    ["sara/demo", "https://github.com/sara/demo", "https://github.com/sara/demo.git", "sara/demo/"],
)
def test_parse_github_repo(value):
    assert projects.parse_github_repo(value) == "sara/demo"


@pytest.mark.parametrize(
    ("parser", "value"),
    [
        (projects.parse_slack_channel, "general"),
        (projects.parse_clickup_list, "my list"),
        (projects.parse_github_repo, "not a repo"),
    ],
)
def test_invalid_links_rejected(parser, value):
    with pytest.raises(projects.InvalidProject):
        parser(value)


VALUES = {
    "name": "Campus Events",
    "slack_channel_id": "C0123ABCD45",
    "clickup_list_id": "901234567",
    "github_repo": "sara/demo",
}


def test_create_update_delete_project(tmp_json):
    _, path = tmp_json
    project = projects.create_project("owner-1", VALUES, path)
    assert projects.find_by_channel("C0123ABCD45", path).id == project.id
    updated = projects.update_project(project.id, {"name": "Renamed"}, path)
    assert updated.name == "Renamed"
    projects.delete_project(project.id, path)
    assert projects.get_project(project.id, path) is None


def test_link_can_belong_to_one_project_only(tmp_json):
    _, path = tmp_json
    projects.create_project("owner-1", VALUES, path)
    with pytest.raises(projects.LinkInUse):
        projects.create_project("owner-2", {**VALUES, "name": "Other"}, path)


def test_missing_required_field_rejected(tmp_json):
    _, path = tmp_json
    with pytest.raises(projects.InvalidProject):
        projects.create_project("owner-1", {"name": "No links"}, path)


def test_write_atomic_replaces_whole_file(tmp_path):
    target = tmp_path / "data.json"
    jsonstore.write_atomic(target, json.dumps({"v": 1}))
    jsonstore.write_atomic(target, json.dumps({"v": 2}))
    assert json.loads(target.read_text()) == {"v": 2}
    assert [p.name for p in tmp_path.iterdir()] == ["data.json"]  # no temp files left


def test_create_exclusive_never_overwrites(tmp_path):
    target = tmp_path / "data.json"
    assert jsonstore.create_exclusive(target, "first") is True
    assert jsonstore.create_exclusive(target, "second") is False
    assert target.read_text() == "first"


def test_corrupt_projects_file_is_reported_not_overwritten(tmp_json):
    _, path = tmp_json
    path.write_text("{ not json")
    with pytest.raises(projects.ProjectsFileError):
        projects.load_projects(path)
    assert path.read_text() == "{ not json"
