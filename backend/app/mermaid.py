"""A structural check on generated Mermaid source.

The DESIGN stage constrains the model to a schema, but a schema can only say
"this field is a string" — it cannot say "this string parses as Mermaid". A
diagram that fails to parse is invisible until it reaches the dashboard or a
README, by which point the run is finished and the demo is live.

So the source is checked here and the stage re-prompts once on failure. The
check is deliberately structural rather than a real parser: a Mermaid parser
means Node and a subprocess, and the failures that actually happen are a small,
well-known set.

The one that dominates is unquoted punctuation in a node label. ``A[Log in
(SSO)]`` is a parse error; ``A["Log in (SSO)"]`` is fine. The model is told to
quote every label, and :func:`check` enforces it.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

#: Every diagram header Mermaid recognises that this project might produce.
KNOWN_HEADERS = (
    "flowchart",
    "graph",
    "sequenceDiagram",
    "classDiagram",
    "erDiagram",
    "stateDiagram-v2",
    "stateDiagram",
    "journey",
    "gantt",
    "C4Context",
    "C4Container",
    "C4Component",
)

#: Lines that may legally precede the diagram header.
_PREAMBLE = re.compile(r"^\s*(%%.*|---|title:.*|config:.*|\s*)$")

#: A node label: an opening bracket, a non-greedy label, the first closer. Kept
#: non-greedy on purpose — for ``A[Log in (SSO)]`` it captures ``Log in (SSO``,
#: which is exactly the unbalanced content that has to be reported.
_LABEL = re.compile(r"([\[\({]{1,2})([^\n]*?)([\]\)}]{1,2})")

#: Characters that genuinely break an unquoted label. Colons and commas are
#: deliberately absent: Mermaid tolerates them, and flagging them would cost a
#: re-prompt for a diagram that would have rendered.
_NEEDS_QUOTING = re.compile(r"""[(){}\[\]<>#;"']""")

#: Entity-relationship cardinality, e.g. ``||--o{`` in ``CUSTOMER ||--o{ ORDER``.
#: These braces and pipes are operators, not brackets, so they are removed
#: before the balance check rather than counted by it.
_ER_CARDINALITY = re.compile(r"[|}o]{1,2}(?:--|\.\.)[|{o]{1,2}")


@dataclass
class MermaidProblem:
    line: int
    message: str

    def __str__(self) -> str:
        return f"line {self.line}: {self.message}"


def strip_fences(source: str) -> str:
    """Remove markdown code fences the model sometimes wraps around the source."""
    text = source.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    lines = lines[1:]
    while lines and lines[-1].strip().startswith("```"):
        lines.pop()
    return "\n".join(lines).strip()


def header_of(source: str) -> str | None:
    """The diagram type this source declares, or None if it declares none."""
    for line in strip_fences(source).splitlines():
        if _PREAMBLE.match(line):
            continue
        stripped = line.strip()
        for header in KNOWN_HEADERS:
            if stripped == header or stripped.startswith(header + " "):
                return header
        return None
    return None


def check(source: str, *, expected_headers: tuple[str, ...] = ()) -> list[MermaidProblem]:
    """Structural problems in ``source``. An empty list means it looks parseable."""
    text = strip_fences(source)
    if not text:
        return [MermaidProblem(1, "the diagram is empty")]

    problems: list[MermaidProblem] = []

    header = header_of(text)
    if header is None:
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        problems.append(
            MermaidProblem(
                1,
                f"does not start with a Mermaid diagram type (found {first[:40]!r}); "
                f"expected one of {', '.join(expected_headers or KNOWN_HEADERS)}",
            )
        )
    elif expected_headers and header not in expected_headers:
        problems.append(
            MermaidProblem(
                1, f"is a {header} diagram but should be one of {', '.join(expected_headers)}"
            )
        )

    problems.extend(_label_problems(text))
    problems.extend(_balance_problems(text))
    return problems


def _label_problems(text: str) -> list[MermaidProblem]:
    """Node labels whose content needs quoting but is not quoted."""
    problems: list[MermaidProblem] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if line.strip().startswith("%%"):
            continue
        line = _ER_CARDINALITY.sub(" ", line)
        for _, label, _ in _LABEL.findall(line):
            content = label.strip()
            if not content or content.startswith('"') or content.startswith("'"):
                continue
            if _NEEDS_QUOTING.search(content):
                problems.append(
                    MermaidProblem(
                        number,
                        f"node label {content[:40]!r} contains punctuation and must be "
                        'quoted, as in A["like this"]',
                    )
                )
    return problems


def _balance_problems(text: str) -> list[MermaidProblem]:
    """Brackets left open outside of quoted strings."""
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[tuple[str, int]] = []
    in_quote: str | None = None

    for number, line in enumerate(text.splitlines(), start=1):
        if line.strip().startswith("%%"):
            continue
        line = _ER_CARDINALITY.sub(" ", line)
        for char in line:
            if in_quote:
                if char == in_quote:
                    in_quote = None
                continue
            if char in "\"'":
                in_quote = char
            elif char in "([{":
                stack.append((char, number))
            elif char in ")]}" and stack and stack[-1][0] == pairs[char]:
                stack.pop()
            elif char in ")]}":
                return [MermaidProblem(number, f"unmatched closing {char!r}")]
        in_quote = None  # quotes do not span lines in Mermaid

    if stack:
        char, number = stack[-1]
        return [MermaidProblem(number, f"unclosed {char!r}")]
    return []


def describe(problems: list[MermaidProblem]) -> str:
    return "; ".join(str(problem) for problem in problems)


# --------------------------------------------------------------------------
# Real parsing
#
# The structural check above catches the common failures cheaply, but only
# Mermaid's own parser knows its grammar. When Node and the dashboard's
# node_modules are present, every diagram is also parsed by the exact Mermaid
# version the dashboard renders with. Without them, the structural check alone
# applies, as before.
# --------------------------------------------------------------------------

_CHECK_SCRIPT = Path(__file__).resolve().parents[2] / "frontend" / "scripts" / "mermaid-check.mjs"
_PARSER_TIMEOUT_SECONDS = 60
_parser_warned = False


def parse_errors(sources: list[str]) -> list[str | None] | None:
    """Mermaid's verdict on each source: None if it parses, else the error.

    Returns None (not a list) when the parser cannot be run at all, so callers
    can tell "no errors" from "not checked".
    """
    global _parser_warned
    node = shutil.which("node")
    if not node or not _CHECK_SCRIPT.exists() or not sources:
        if not _parser_warned and sources:
            log.warning("Mermaid parser unavailable (needs node and frontend/node_modules)")
            _parser_warned = True
        return None
    try:
        completed = subprocess.run(
            [node, str(_CHECK_SCRIPT)],
            input=json.dumps(sources),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=_PARSER_TIMEOUT_SECONDS,
            cwd=_CHECK_SCRIPT.parent,
        )
        results = json.loads(completed.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        log.warning("Mermaid parser failed to run: %s", exc)
        return None
    if not isinstance(results, list) or len(results) != len(sources):
        return None
    return [_first_lines(error) if error else None for error in results]


def _first_lines(error: str, limit: int = 3) -> str:
    """Mermaid errors carry a caret diagram; the first lines say what broke."""
    return " ".join(line.strip() for line in error.splitlines()[:limit] if line.strip())


# --------------------------------------------------------------------------
# Known-safe repairs
#
# Mistakes models make repeatedly whose fix is unambiguous. Applied before
# checking, so a whole diagram is not regenerated over one stray token.
# --------------------------------------------------------------------------

#: `a -- "" --> b` and `a -->|""| b`: an empty edge label is a parse error.
_EMPTY_DASH_LABEL = re.compile(r'\s--\s*""\s*(-->|-\.->|==>)')
_EMPTY_PIPE_LABEL = re.compile(r'(-->|-\.->|==>|---)\s*\|\s*""\s*\|')

#: An erDiagram attribute line: type, name, then keys and an optional comment.
_ER_ATTRIBUTE = re.compile(r'^(\s*)([\w\[\]()-]+)\s+([\w-]+)((?:\s+[^\s"]+)*)(\s+"[^"]*")?\s*$')
_ER_KEYS = {"PK", "FK", "UK"}


#: Class-diagram habits in a flowchart: `a ..> b`, and `a --> b : "label"`.
_COLON_LABEL_EDGE = re.compile(
    r'^(\s*)([\w-]+)\s*(\.\.>|-\.->|-->|==>|---)\s*([\w-]+)\s*:\s*"?([^"\n]*?)"?\s*$',
    re.MULTILINE,
)
_CLASS_DOTTED_ARROW = re.compile(r"(?<=\s)\.\.>(?=\s)")

#: Sequence notes: `over` takes at most two participants, `left/right of` one.
_NOTE_OVER = re.compile(r"^(\s*note\s+over\s+)([^:\n]+)(:)", re.IGNORECASE | re.MULTILINE)
_NOTE_SIDE = re.compile(
    r"^(\s*note\s+(?:left|right)\s+of\s+)([^:\n]+)(:)", re.IGNORECASE | re.MULTILINE
)
#: Text after the first colon of a message or note; a `;` there ends the statement.
_SEQ_TEXT = re.compile(r"^([^:\n]*(?:->|note\s)[^:\n]*:)(.*)$", re.IGNORECASE | re.MULTILINE)


def repair(source: str, header: str | None = None) -> str:
    """Fix the unambiguous mistakes in ``source``; leave everything else alone."""
    header = header or header_of(source)
    if header in ("flowchart", "graph"):
        source = _EMPTY_DASH_LABEL.sub(r" \1", source)
        source = _EMPTY_PIPE_LABEL.sub(r"\1", source)
        source = _COLON_LABEL_EDGE.sub(_pipe_label, source)
        source = _CLASS_DOTTED_ARROW.sub("-.->", source)
    elif header == "erDiagram":
        source = _repair_er_attributes(source)
    elif header == "sequenceDiagram":
        source = _NOTE_OVER.sub(_first_and_last, source)
        source = _NOTE_SIDE.sub(_first_only, source)
        source = _SEQ_TEXT.sub(lambda m: m.group(1) + m.group(2).replace(";", ","), source)
    return source


def _pipe_label(match: re.Match) -> str:
    indent, a, arrow, b, label = match.groups()
    arrow = "-.->" if arrow == "..>" else arrow
    label = label.strip()
    return f'{indent}{a} {arrow}|"{label}"| {b}' if label else f"{indent}{a} {arrow} {b}"


def _participants(text: str) -> list[str]:
    return [p.strip() for p in text.split(",") if p.strip()]


def _first_and_last(match: re.Match) -> str:
    names = _participants(match.group(2))
    span = ",".join([names[0], names[-1]] if len(names) > 1 else names)
    return f"{match.group(1)}{span}{match.group(3)}"


def _first_only(match: re.Match) -> str:
    return f"{match.group(1)}{_participants(match.group(2))[0]}{match.group(3)}"


def _repair_er_attributes(source: str) -> str:
    """Drop words Mermaid does not allow after an attribute name.

    Only PK, FK and UK may follow the name (comma-separated), then an optional
    quoted comment. Models add NULLABLE, UNIQUE, NOT NULL and the like, which
    breaks the whole diagram. Anything dropped is kept in the comment.
    """
    lines = source.splitlines()
    depth = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.endswith("{"):
            depth += 1
            continue
        if stripped == "}":
            depth = max(0, depth - 1)
            continue
        if depth == 0 or not stripped or stripped.startswith("%%"):
            continue
        match = _ER_ATTRIBUTE.match(line)
        if not match:
            continue
        indent, kind, name, extras, comment = match.groups()
        words = [w for w in re.split(r"[\s,]+", extras or "") if w]
        keys = [w for w in words if w.upper() in _ER_KEYS]
        dropped = [w for w in words if w.upper() not in _ER_KEYS]
        if not dropped:
            continue
        note = (comment or "").strip().strip('"')
        note = " ".join(filter(None, [note, " ".join(dropped).lower()]))
        rebuilt = f"{indent}{kind} {name}"
        if keys:
            rebuilt += " " + ",".join(k.upper() for k in keys)
        rebuilt += f' "{note}"'
        lines[index] = rebuilt
    return "\n".join(lines)
