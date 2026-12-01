"""The pipeline's CrewAI agents.

Each LLM stage is carried out by its own CrewAI agent: a role, a goal, and a
backstory (the stage's detailed instructions), given one task whose output is
the stage's Pydantic schema. The agent runs as a single-agent, single-task
crew, so the engine (:mod:`app.orchestrator.engine`) still owns ordering, the
Slack approval gate, re-runs with feedback and the audit trail. CrewAI owns
the agent itself: its prompt framing, the call to the model, and parsing the
structured result.

:func:`run_agent` returns the same :class:`~app.llm.client.LLMResult` as
:func:`~app.llm.client.generate_structured`, so a stage does not care which
one ran. ``AGENT_FRAMEWORK=direct`` in .env switches every stage back to the
plain OpenAI call, as a fallback if CrewAI misbehaves on the day.

CrewAI's anonymous telemetry and trace upload are turned off below, before
CrewAI is imported: stakeholder conversations must not leave the machine except
to the model provider.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass

# Must run before `import crewai`, which reads these at import time.
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
os.environ.setdefault("CREWAI_DISABLE_VERSION_CHECK", "true")

from crewai import LLM, Agent, Crew, Process, Task  # noqa: E402
from pydantic import BaseModel, ValidationError  # noqa: E402

from app import audit  # noqa: E402
from app.config import settings  # noqa: E402
from app.llm.client import (  # noqa: E402
    LLMError,
    LLMOutputError,
    LLMQuotaError,
    LLMResult,
    generate_structured,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentProfile:
    """Who an agent is. Its detailed instructions arrive per task as the backstory."""

    role: str
    goal: str


REQUIREMENTS_ANALYST = AgentProfile(
    role="Requirements Analyst",
    goal="Turn a stakeholder conversation into complete, unambiguous, prioritised requirements",
)
PROJECT_PLANNER = AgentProfile(
    role="Project Planner",
    goal="Draft a realistic project plan, with phases, milestones and risks, from the requirements",
)
WBS_SPECIALIST = AgentProfile(
    role="Work Breakdown Specialist",
    goal="Decompose the approved plan into estimated, dependency-ordered tasks a team can execute",
)
SOLUTION_ARCHITECT = AgentProfile(
    role="Solution Architect",
    goal="Design the system as precise Mermaid diagrams specific to this project",
)
DIAGRAM_REVIEWER = AgentProfile(
    role="Diagram Reviewer",
    goal="Fix Mermaid diagrams that fail to render, without changing what they describe",
)
PROTOTYPE_DEVELOPER = AgentProfile(
    role="Prototype Developer",
    goal="Build a clickable low-fidelity prototype that demonstrates the planned features",
)
SCHEDULE_RECOVERY = AgentProfile(
    role="Schedule Recovery Planner",
    goal="Propose realistic new due dates that absorb slipped tasks while respecting dependencies",
)


def _llm(model: str, max_output_tokens: int) -> LLM:
    return LLM(
        model=model,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        # The API rejects a cap above what the model allows rather than clamping.
        max_completion_tokens=min(max_output_tokens, settings.llm_max_output_tokens),
        max_retries=settings.llm_max_retries,
        timeout=180.0,
    )


def _openai_error(exc: BaseException) -> BaseException | None:
    """The OpenAI SDK error behind whatever CrewAI raised, if there is one."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if type(current).__module__.startswith("openai"):
            return current
        current = current.__cause__ or current.__context__
    return None


def _translate(exc: Exception, model: str) -> LLMError:
    """The same user-facing failures the direct client reports, for the same causes."""
    api_error = _openai_error(exc)
    status = getattr(api_error, "status_code", None)
    code = getattr(api_error, "code", None)
    detail = str(api_error or exc)[:300]
    if status in (401, 403):
        return LLMError(f"OpenAI rejected the API key ({detail}). Check OPENAI_API_KEY.")
    if status == 402 or code == "insufficient_quota":
        return LLMQuotaError(
            f"OpenAI reports no quota or credit left ({detail}). "
            "Add billing at https://platform.openai.com/settings/organization/billing."
        )
    if status == 404:
        return LLMError(f"OpenAI cannot serve model {model!r} ({detail}). Check LLM_MODEL.")
    if status == 429:
        return LLMQuotaError(
            f"OpenAI rate limit reached and retries did not help ({detail}). "
            "Wait a minute, or set LLM_MODEL to a different model."
        )
    return LLMError(f"CrewAI agent call failed: {type(exc).__name__}: {detail}")


async def run_agent[TModel: BaseModel](
    agent: AgentProfile,
    *,
    output_model: type[TModel],
    system: str,
    user: str,
    max_output_tokens: int = 16_000,
    model: str | None = None,
    repair_attempts: int = 1,
) -> LLMResult[TModel]:
    """Have ``agent`` carry out one task and return its validated output.

    ``system`` becomes the agent's backstory and ``user`` the task, so the
    stage's prompts are used unchanged. CrewAI asks the model for
    ``output_model`` as structured output; the result is validated again here
    against the same model, and if it fails (on a constraint the provider does
    not enforce) the agent is asked once to correct it.
    """
    if settings.agent_framework.lower() == "direct":
        return await generate_structured(
            output_model=output_model,
            system=system,
            user=user,
            max_output_tokens=max_output_tokens,
            model=model,
            repair_attempts=repair_attempts,
        )

    if not settings.openai_api_key:
        raise LLMError(
            "OPENAI_API_KEY is not set. Create a key at "
            "https://platform.openai.com/api-keys and put it in .env"
        )

    model = model or settings.llm_model
    prompt = user
    last_error: Exception | None = None
    total_in = total_out = total_thought = 0
    started = time.perf_counter()

    for attempt in range(repair_attempts + 1):
        crew_agent = Agent(
            role=agent.role,
            goal=agent.goal,
            backstory=system,
            llm=_llm(model, max_output_tokens),
            allow_delegation=False,
            verbose=False,
        )
        task = Task(
            description=prompt,
            expected_output=(
                f"A single {output_model.__name__} object that satisfies the required schema."
            ),
            agent=crew_agent,
            output_pydantic=output_model,
        )
        crew = Crew(
            agents=[crew_agent],
            tasks=[task],
            process=Process.sequential,
            verbose=False,
        )

        try:
            # No `inputs`: CrewAI would otherwise treat every {...} in the
            # prompts (JSON, Mermaid) as a template variable.
            output = await crew.kickoff_async()
        except Exception as exc:  # noqa: BLE001 - mapped to the pipeline's own errors
            error = _translate(exc, model)
            audit.record_llm(
                model=model,
                ok=False,
                duration_ms=int((time.perf_counter() - started) * 1000),
                input_tokens=total_in,
                output_tokens=total_out,
                output_model=output_model.__name__,
                agent=agent.role,
                error=str(error)[:500],
            )
            raise error from exc

        usage = output.token_usage
        total_in += usage.prompt_tokens
        total_out += usage.completion_tokens
        total_thought += getattr(usage, "reasoning_tokens", 0) or 0
        raw = output.raw or ""

        try:
            data = (
                output_model.model_validate(output.pydantic.model_dump())
                if isinstance(output.pydantic, BaseModel)
                else output_model.model_validate_json(raw)
            )
        except ValidationError as exc:
            last_error = exc
            log.warning(
                "%s (%s) output failed validation (attempt %d/%d): %s",
                agent.role,
                output_model.__name__,
                attempt + 1,
                repair_attempts + 1,
                exc,
            )
            prompt = (
                f"{user}\n\n"
                "Your previous response did not satisfy the required schema.\n"
                f"Response:\n{raw}\n\n"
                f"Validation errors:\n{exc}\n\n"
                "Produce a corrected response that satisfies the schema exactly."
            )
            continue

        duration_ms = int((time.perf_counter() - started) * 1000)
        audit.record_llm(
            model=model,
            ok=True,
            duration_ms=duration_ms,
            input_tokens=total_in,
            output_tokens=total_out,
            thought_tokens=total_thought,
            output_model=output_model.__name__,
            agent=agent.role,
        )
        log.info(
            "CrewAI agent %r produced %s in %.1fs (%d/%d tokens)",
            agent.role,
            output_model.__name__,
            duration_ms / 1000,
            total_in,
            total_out,
        )
        return LLMResult(
            data=data,
            raw_text=raw,
            model=model,
            input_tokens=total_in,
            output_tokens=total_out,
            thought_tokens=total_thought,
            duration_ms=duration_ms,
        )

    audit.record_llm(
        model=model,
        ok=False,
        duration_ms=int((time.perf_counter() - started) * 1000),
        input_tokens=total_in,
        output_tokens=total_out,
        output_model=output_model.__name__,
        agent=agent.role,
        error=str(last_error)[:500],
    )
    raise LLMOutputError(
        f"{agent.role}: {output_model.__name__} output failed validation after "
        f"{repair_attempts + 1} attempts: {last_error}"
    ) from last_error
