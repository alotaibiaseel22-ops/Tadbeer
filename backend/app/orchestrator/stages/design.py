"""DESIGN — turn the approved plan into four Mermaid views of the system."""

from __future__ import annotations

import asyncio
import json
import logging
import re

from app.config import settings
from app.llm.crew import DIAGRAM_REVIEWER, SOLUTION_ARCHITECT, run_agent
from app.mermaid import check, describe, parse_errors, repair, strip_fences
from app.models import ArtifactKind, StageKind
from app.orchestrator.base import (
    ProducedArtifact,
    StageContext,
    StageFailed,
    StageResult,
    artifact_data,
    revision_context,
)
from app.schemas.design import ALLOWED_HEADERS, Diagram, DiagramKind, SystemDesign

log = logging.getLogger(__name__)

SYSTEM = """\
You are a senior software architect writing the design section of a technical
specification. Design the system described by the approved plan and
requirements, and express it as four detailed Mermaid diagrams that an
engineering team could build from. A generic diagram that would fit any app is
a failure: every node, entity, attribute and message must come from this
project's actual features, actors and constraints.

Produce exactly four diagrams, one of each kind:

* USE_CASE (`flowchart LR`)
  - Every actor from the requirements as a circle node, e.g. member(("Gym Member")),
    placed outside the system.
  - The system as a `subgraph` boundary, with use cases grouped into nested
    subgraphs per feature area (e.g. "Profile", "Workouts", "Progress").
  - One use case per functional requirement, named as a verb phrase, plus the
    supporting use cases they need (sign in, validate input, send reminder).
  - Edges from each actor to every use case it performs; dotted edges labelled
    "include" or "extend" between use cases where one depends on another.
  - External systems (email, payment, auth, notification providers) as actors
    when the requirements imply them. Aim for 15 to 30 nodes.

* ARCHITECTURE (`flowchart TB`)
  - Layers as subgraphs: Client, API / Backend, Services or Domain modules,
    Data, External services.
  - Concrete components named after the technology choices (e.g. "React SPA",
    "REST API (FastAPI)", "Auth service", "PostgreSQL", "Redis cache",
    "Object storage", "Scheduler / worker", "Email provider").
  - One backend module per major feature area.
  - Every edge labelled with what flows and how: -->|"HTTPS / JSON"|,
    -->|"SQL"|, -->|"enqueue reminder job"|.
  - Include cross-cutting pieces the requirements need: authentication,
    background jobs, caching, logging/monitoring. Aim for 12 to 25 nodes.

* ERD (`erDiagram`)
  - Every persistent entity the features need, including join tables for
    many-to-many relationships. Aim for 6 to 12 entities.
  - Every entity has an attribute block listing typed attributes, with keys
    marked: `uuid id PK`, `uuid user_id FK`, `string email UK`, timestamps, and
    the domain fields the features need (e.g. `int reps`, `decimal weight_kg`,
    `date performed_on`, `string status`).
  - Every relationship has correct cardinality and a verb label:
    USER ||--o{ WORKOUT : "logs".

* SEQUENCE (`sequenceDiagram`)
  - The single most important end-to-end flow, with `autonumber`.
  - Participants for the actor and each component it really passes through:
    UI, API, auth, the relevant services, database, and any external service.
  - Concrete messages: real endpoints and operations (POST /api/workouts,
    SELECT ... , INSERT ...), with return messages using -->>.
  - Show authentication/token validation, input validation, the main
    persistence steps, and at least one `alt` block for an error or
    alternative path (invalid input, unauthorised, not found).
  - A `Note over` or two where a business rule applies. Do not use
    activate/deactivate or +/- activation markers. Aim for 15 to 30 messages.

Mermaid rules, which matter because invalid source will not render:

* Emit Mermaid source only. Never wrap it in markdown code fences.
* Start each diagram with its type line exactly as given above.
* Quote every node label: write A["Log in (SSO)"], never A[Log in (SSO)].
* Quote every edge label: -->|"HTTPS / JSON"|, never -->|HTTPS (JSON)|.
* Node and participant ids are short alphanumeric words (apiGateway, db1);
  never use `end`, `graph` or `subgraph` as an id.
* In erDiagram, entity names are UPPER_SNAKE_CASE words with no spaces and
  attribute types are single words (string, int, uuid, decimal, date,
  datetime, boolean, text).
* In sequenceDiagram, write aliases without quotes (`participant api as REST API`),
  keep brackets and quotes out of message text where you can, and close every
  `alt`, `opt`, `loop` and `par` block with `end`.

Each diagram's explanation should say what it shows and point out the key
design decisions visible in it. Design only what the plan and requirements
call for: detailed, but not invented.
"""

USER_TEMPLATE = """\
Design the system for this approved plan.

<plan>
{plan}
</plan>

<requirements>
{requirements}
</requirements>
"""

FEEDBACK_TEMPLATE = """\

The project manager reviewed the previous design and asked for changes:

<feedback>
{feedback}
</feedback>

Revise the design accordingly.
"""

EXPAND_TEMPLATE = """\

Your previous design was valid but too shallow to build from:

{shortfalls}

Here it is:

<previous_design>
{previous}
</previous_design>

Produce all four diagrams again, keeping what is there and adding the missing
detail from the plan and requirements, until each one meets its target in the
instructions. Follow the same Mermaid rules. Write each explanation and the
overview as a description of the final design for a reader who never saw the
earlier version: never say what was added, expanded or changed.
"""

#: The least each diagram must show before it is accepted without an expansion
#: pass: flowchart nodes, ERD entities, or sequence messages.
MINIMUM_DETAIL: dict[DiagramKind, tuple[int, str]] = {
    DiagramKind.USE_CASE: (14, "nodes (actors and use cases)"),
    DiagramKind.ARCHITECTURE: (12, "components"),
    DiagramKind.ERD: (6, "entities"),
    DiagramKind.SEQUENCE: (14, "messages"),
}

_FLOW_NODE = re.compile(r"\b([A-Za-z_]\w*)\s*(?:\(\(|\[\[|\[\(|\[|\(|\{\{|\{|>)")
_ER_ENTITY = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*\{\s*$", re.MULTILINE)
_SEQ_MESSAGE = re.compile(r"^\s*[\w\"]+\s*-[-x)]*>>?[+-]?\s*[\w\"]+\s*:", re.MULTILINE)

REPAIR_TEMPLATE = """\

Your previous design was missing these diagrams:

{problems}

Produce all four diagrams, one of each kind.
"""

FIX_SYSTEM = """\
You fix Mermaid diagrams that fail to parse. Return the same diagram with the
syntax error corrected and everything else kept: same kind, title, nodes,
relationships and level of detail. Change only what the error requires, then
check the rest of the source for the same mistake and fix it everywhere.

Rules that commonly cause the errors:
* flowchart: quote every node label A["Text"]; edge labels go between pipes,
  A -->|"label"| B, never after a colon; dotted arrows are -.->, never ..>;
  never use end, graph or subgraph as a node id.
* erDiagram: an attribute is `type name`, optionally followed only by PK, FK
  or UK and a quoted comment; nothing else (no NULLABLE, NOT NULL, UNIQUE).
* sequenceDiagram: `Note over` takes one or two participants, `Note left of`
  and `Note right of` take one; no semicolons in message or note text; every
  alt, opt, loop and par block is closed with `end`; no activate/deactivate.

Emit Mermaid source only, without code fences.
"""

FIX_TEMPLATE = """\
This {kind} diagram does not parse.

Error:
{error}

Source:
{source}
"""


class DesignStage:
    """Stage 4: draw the system design as Mermaid diagrams, one per DiagramKind."""

    kind = StageKind.DESIGN

    async def run(self, ctx: StageContext) -> StageResult:
        """Generate diagrams, repair any that fail to parse, then deepen shallow ones.

        Steps: (1) one full generation; (2) a second one only if whole diagram
        kinds are missing; (3) up to FIX_ROUNDS targeted fixes of broken
        diagrams, in parallel; (4) one optional expansion pass. Each diagram
        becomes its own DIAGRAM artifact with the Mermaid source as its text.
        """
        plan = artifact_data(ctx.run, ArtifactKind.PLAN)
        requirements = artifact_data(ctx.run, ArtifactKind.REQUIREMENTS)

        prompt = USER_TEMPLATE.format(
            plan=json.dumps(plan, indent=2),
            requirements=json.dumps(requirements, indent=2),
        )
        if ctx.feedback:
            prompt += revision_context(ctx.run, ArtifactKind.DIAGRAM)
            prompt += FEEDBACK_TEMPLATE.format(feedback=ctx.feedback)

        # [input, output] token totals across every model call in this stage.
        # A list, so the nested functions below can add to it in place.
        tokens = [0, 0]

        async def generate(user: str) -> SystemDesign:
            """One full design from the architect agent, normalised."""
            result = await run_agent(
                SOLUTION_ARCHITECT,
                output_model=SystemDesign,
                system=SYSTEM,
                user=user,
                max_output_tokens=16_000,
                model=settings.llm_design_model or None,
            )
            tokens[0] += result.input_tokens
            tokens[1] += result.output_tokens
            return _normalise(result.data)

        async def fix(diagram: Diagram, error: str) -> Diagram:
            """Send one broken diagram plus Mermaid's parse error to the reviewer agent."""
            result = await run_agent(
                DIAGRAM_REVIEWER,
                output_model=Diagram,
                system=FIX_SYSTEM,
                user=FIX_TEMPLATE.format(
                    kind=diagram.kind.value, error=error, source=diagram.mermaid
                ),
                max_output_tokens=8_000,
                model=settings.llm_design_model or None,
                repair_attempts=0,
            )
            tokens[0] += result.input_tokens
            tokens[1] += result.output_tokens
            fixed = result.data.model_copy(update={"kind": diagram.kind})
            return _normalise_diagram(fixed)

        # Valid diagrams are pooled per kind across every call, so a fix or an
        # expansion can only replace a diagram with a valid, more detailed one.
        # A diagram that fails to parse is sent back alone with Mermaid's error,
        # which works far better than regenerating all four.
        pool: dict[DiagramKind, Diagram] = {}
        broken: dict[DiagramKind, Diagram] = {}
        latest = await generate(prompt)
        problems = await _admit(latest, pool, broken)

        if any(kind not in broken for kind in problems):
            # Kinds the model left out entirely need a full generation.
            latest = await generate(prompt + REPAIR_TEMPLATE.format(problems=_report(problems)))
            problems = await _admit(latest, pool, broken)

        for round_number in range(FIX_ROUNDS):
            targets = [kind for kind in problems if kind in broken]
            if not targets:
                break
            log.warning("DESIGN fixing round %d: %s", round_number + 1, _report(problems))
            # Fix all broken diagrams at once. return_exceptions=True means one
            # failed fix does not cancel the others; failures are filtered out.
            fixed = await asyncio.gather(
                *(fix(broken[kind], problems[kind]) for kind in targets),
                return_exceptions=True,
            )
            remaining = await _admit_diagrams(
                [d for d in fixed if isinstance(d, Diagram)], pool, broken
            )
            # Still broken: the fix's own error if it ran, else the old one.
            problems = {
                kind: remaining.get(kind, problem)
                for kind, problem in problems.items()
                if kind not in pool
            }

        if not pool:
            raise StageFailed(
                "None of the generated diagrams could be made to parse:\n" + _report(problems)
            )
        skipped = [kind for kind in DiagramKind if kind not in pool]
        if skipped:
            # Better three good diagrams than a failed run: the rest of the
            # pipeline only needs some design to build from.
            log.warning("DESIGN continuing without: %s", _report(problems))
        design = latest.model_copy(update={"diagrams": _ordered(pool)})

        # Smaller models stop well short of the targets in SYSTEM. One expansion
        # pass; only its valid, more detailed diagrams are taken.
        shortfalls = _shortfalls(design)
        if shortfalls:
            log.info("DESIGN too shallow, expanding: %s", shortfalls)
            expanded = await generate(
                prompt
                + EXPAND_TEMPLATE.format(
                    shortfalls=shortfalls, previous=design.model_dump_json(indent=2)
                )
            )
            rejected = await _admit(expanded, pool, {})
            if rejected:
                log.warning("expansion kept the earlier version of: %s", _report(rejected))
            design = design.model_copy(update={"diagrams": _ordered(pool)})
            skipped = [kind for kind in DiagramKind if kind not in pool]
        input_tokens, output_tokens = tokens

        return StageResult(
            artifacts=[
                ProducedArtifact(
                    kind=ArtifactKind.DIAGRAM,
                    name=diagram.title,
                    data={
                        "kind": diagram.kind.value,
                        "title": diagram.title,
                        "explanation": diagram.explanation,
                        "overview": design.overview,
                        "technology_choices": design.technology_choices,
                    },
                    text=diagram.mermaid,
                )
                for diagram in design.diagrams
            ],
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            summary=(
                f"{len(design.diagrams)} diagrams: "
                + ", ".join(d.kind.value.lower().replace("_", " ") for d in design.diagrams)
                + (
                    f" ({', '.join(k.value.lower().replace('_', ' ') for k in skipped)}"
                    " could not be drawn)"
                    if skipped
                    else ""
                )
            ),
        )


#: Rounds of single-diagram fixes before a diagram is left out.
FIX_ROUNDS = 2


def _normalise_diagram(diagram: Diagram) -> Diagram:
    """Strip fences and apply the known-safe repairs."""
    source = strip_fences(diagram.mermaid)
    if diagram.kind == DiagramKind.SEQUENCE:
        source = _strip_activations(source)
    return diagram.model_copy(update={"mermaid": repair(source)})


def _normalise(design: SystemDesign) -> SystemDesign:
    """Normalise every diagram and keep one per kind.

    The model occasionally returns a kind twice (one per flow it found
    important); the dashboard shows one tab per kind.
    """
    best: dict[DiagramKind, Diagram] = {}
    for diagram in map(_normalise_diagram, design.diagrams):
        current = best.get(diagram.kind)
        if current is None or detail_count(diagram) > detail_count(current):
            best[diagram.kind] = diagram
    return design.model_copy(update={"diagrams": list(best.values())})


async def _diagram_problems(diagrams: list[Diagram]) -> dict[DiagramKind, str]:
    """What is wrong with each diagram that has a problem.

    The structural check runs first; diagrams that pass it are then parsed by
    Mermaid itself, when Node is available, which catches grammar errors the
    structural check cannot see.
    """
    problems: dict[DiagramKind, str] = {}
    for diagram in diagrams:
        found = check(diagram.mermaid, expected_headers=ALLOWED_HEADERS[diagram.kind])
        if found:
            problems[diagram.kind] = describe(found)

    to_parse = [d for d in diagrams if d.kind not in problems]
    verdicts = await asyncio.to_thread(parse_errors, [d.mermaid for d in to_parse])
    for diagram, error in zip(to_parse, verdicts or [], strict=False):
        if error:
            problems[diagram.kind] = f"Mermaid cannot parse it: {error}"
    return problems


async def _admit_diagrams(
    diagrams: list[Diagram],
    pool: dict[DiagramKind, Diagram],
    broken: dict[DiagramKind, Diagram],
) -> dict[DiagramKind, str]:
    """Pool the valid ``diagrams``; remember the invalid ones for fixing.

    A valid diagram replaces the pooled one only if it is more detailed.
    Returns the problem of each diagram that failed.
    """
    problems = await _diagram_problems(diagrams)
    for diagram in diagrams:
        if diagram.kind in problems:
            broken[diagram.kind] = diagram
            continue
        current = pool.get(diagram.kind)
        if current is None or detail_count(diagram) > detail_count(current):
            pool[diagram.kind] = diagram
    return problems


async def _admit(
    design: SystemDesign,
    pool: dict[DiagramKind, Diagram],
    broken: dict[DiagramKind, Diagram],
) -> dict[DiagramKind, str]:
    """Pool a whole design; also report kinds it left out and nothing covers."""
    problems = await _admit_diagrams(design.diagrams, pool, broken)
    produced = {diagram.kind for diagram in design.diagrams}
    for kind in DiagramKind:
        if kind not in produced and kind not in pool:
            problems[kind] = "missing: produce this diagram"
    return {kind: problem for kind, problem in problems.items() if kind not in pool}


def _report(problems: dict[DiagramKind, str]) -> str:
    return "\n".join(f"* {kind.value}: {problem}" for kind, problem in problems.items())


def _ordered(pool: dict[DiagramKind, Diagram]) -> list[Diagram]:
    return [pool[kind] for kind in DiagramKind if kind in pool]


_ACTIVATION_LINE = re.compile(r"^\s*(?:de)?activate\s+\S+\s*$\n?", re.MULTILINE)
_ACTIVATION_MARK = re.compile(r"(-{1,2}(?:>>|>|x|\)))[+-]")
_QUOTED_ALIAS = re.compile(
    r'^(\s*(?:participant|actor)\s+\S+\s+as\s+)"([^"\n]*)"\s*$', re.MULTILINE
)


def _strip_activations(source: str) -> str:
    """Remove activation bars and quoted aliases from a sequence diagram.

    Mermaid refuses to render at all when a deactivation has no matching
    activation, a mistake models make often, and the bars are cosmetic.
    """
    source = _ACTIVATION_MARK.sub(r"\1", _ACTIVATION_LINE.sub("", source))
    # `participant api as "REST API"` renders the quotes literally.
    return _QUOTED_ALIAS.sub(r"\1\2", source)


def detail_count(diagram: Diagram) -> int:
    """Rough size of a diagram in the unit MINIMUM_DETAIL measures it by."""
    # Blank out quoted labels so words inside them are not mistaken for nodes.
    source = re.sub(r'"[^"\n]*"', '""', diagram.mermaid)
    if diagram.kind == DiagramKind.ERD:
        return len(set(_ER_ENTITY.findall(source)))
    if diagram.kind == DiagramKind.SEQUENCE:
        return len(_SEQ_MESSAGE.findall(source))
    ids = set(_FLOW_NODE.findall(source)) - {"subgraph", "flowchart", "graph", "direction"}
    return len(ids)


def _shortfalls(design: SystemDesign) -> str:
    """Diagrams below their minimum detail, as one message for the expand prompt."""
    reports = []
    for diagram in design.diagrams:
        minimum, unit = MINIMUM_DETAIL[diagram.kind]
        count = detail_count(diagram)
        if count < minimum:
            reports.append(
                f"* {diagram.kind.value} has {count} {unit}; it needs at least {minimum}."
            )
    return "\n".join(reports)


def diagram_markdown(diagrams: list[Diagram]) -> str:
    """The diagrams as a markdown section, for the generated repo's README."""
    blocks = []
    for diagram in diagrams:
        blocks.append(
            f"### {diagram.title}\n\n{diagram.explanation}\n\n```mermaid\n{diagram.mermaid}\n```"
        )
    return "\n\n".join(blocks)
