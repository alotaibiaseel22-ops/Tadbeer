"""Unit tests: Mermaid validation and repair, strict output schemas (FR-7.2, FR-4)."""

from app import mermaid
from app.llm.schema import to_output_schema
from app.schemas.requirements import Requirements
from app.schemas.wbs import WbsTask, WorkBreakdownStructure

ERD = """erDiagram
    STUDENT ||--o{ BOOKING : makes
    EVENT ||--o{ BOOKING : has
"""


def test_valid_diagram_has_no_problems():
    assert mermaid.check(ERD, expected_headers=("erDiagram",)) == []


def test_code_fences_are_stripped():
    assert mermaid.header_of("```mermaid\nflowchart TD\n  A --> B\n```") == "flowchart"


def test_empty_diagram_reported():
    assert mermaid.check("   ")[0].message == "the diagram is empty"


def test_missing_header_reported():
    problems = mermaid.check("A --> B")
    assert problems and "does not start with a Mermaid diagram type" in problems[0].message


def test_wrong_diagram_kind_reported():
    problems = mermaid.check("flowchart TD\n A --> B", expected_headers=("erDiagram",))
    assert any("should be one of erDiagram" in p.message for p in problems)


def test_unquoted_punctuation_in_label_reported():
    assert mermaid.check("flowchart TD\n  A[Log in (SSO)] --> B")


def test_quoted_label_accepted():
    assert mermaid.check('flowchart TD\n  A["Log in (SSO)"] --> B') == []


def test_repair_removes_empty_edge_label():
    fixed = mermaid.repair('flowchart TD\n  A -->|""| B')
    assert '""' not in fixed


def test_repair_converts_colon_edge_label():
    fixed = mermaid.repair("flowchart TD\n  A --> B : books")
    assert '|"books"|' in fixed


def test_repair_limits_note_over_to_two_participants():
    fixed = mermaid.repair("sequenceDiagram\n  note over A,B,C: hello")
    assert "note over A,C:" in fixed


def test_strict_schema_closes_every_object():
    schema = to_output_schema(Requirements)

    def objects(node):
        if isinstance(node, dict):
            if "properties" in node:
                yield node
            for value in node.values():
                yield from objects(value)
        elif isinstance(node, list):
            for item in node:
                yield from objects(item)

    found = list(objects(schema))
    assert found
    for obj in found:
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])
    assert "$ref" not in str(schema)


def test_wbs_estimate_is_clamped_to_at_least_one_day():
    task = WbsTask.model_validate(
        {
            "id": "a",
            "phase": "P",
            "name": "Milestone",
            "description": "d",
            "owner_role": "PM",
            "estimate_days": 0,
            "depends_on": [],
            "constraints": [],
        }
    )
    assert task.estimate_days == 1


def test_wbs_round_trip():
    wbs = WorkBreakdownStructure(project_summary="s", tasks=[])
    assert WorkBreakdownStructure.model_validate(wbs.model_dump()) == wbs
