"""Phase 4.1: bounded, model-independent plan state for a numbered Markdown plan.

Only trusted Python execution code may record progress or completion. The parser
never evaluates instructions, invokes tools, or treats planner prose as evidence.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import re
from typing import Iterable


class PlanError(ValueError):
    """Invalid plan or illegal state transition."""


class StepStatus(str, Enum):
    PENDING = " "
    COMPLETE = "x"
    FAILED = "!"


_ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_LINE = re.compile(r"([1-9][0-9]*)\. \[ \] (.+)\Z")
MAX_STEPS = 24
MAX_LINE_LENGTH = 2048
MAX_EVIDENCE_LENGTH = 512
MAX_NO_PROGRESS = 3


@dataclass(frozen=True, slots=True)
class StepSpec:
    step_id: str
    description: str
    tools: tuple[str, ...]
    inputs: str
    completion: str
    dependencies: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StepState:
    spec: StepSpec
    status: StepStatus = StepStatus.PENDING
    attempts: int = 0
    no_progress: int = 0
    evidence: tuple[str, ...] = ()
    failure_reason: str | None = None


def _names(raw: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if allow_empty and raw == "-":
        return ()
    names = tuple(part.strip() for part in raw.split(","))
    if not all(_ID.fullmatch(name) for name in names):
        raise PlanError(f"Invalid identifier list: {raw!r}")
    if len(set(names)) != len(names):
        raise PlanError(f"Duplicate identifier in {raw!r}")
    return names


def parse_plan(markdown: str, *, allowed_tools: Iterable[str]) -> tuple[StepSpec, ...]:
    """Parse a NEW plan; reject forged completion/failure markers and unknown tools.

    Grammar (one step per line, consecutive numbering, no extra prose):
      1. [ ] id | objective | tools=foo,bar | input=... | done=... | requires=-

    Dependencies must reference earlier steps. This guarantees an acyclic graph.
    The completion field is descriptive only; runtime code must verify it.
    """
    if not isinstance(markdown, str):
        raise PlanError("Plan must be Markdown text")
    allowed = frozenset(allowed_tools)
    lines = [line.strip() for line in markdown.splitlines() if line.strip()]
    if not 1 <= len(lines) <= MAX_STEPS:
        raise PlanError(f"Plan must contain 1–{MAX_STEPS} steps")
    specs: list[StepSpec] = []
    seen: set[str] = set()
    for number, line in enumerate(lines, 1):
        if len(line) > MAX_LINE_LENGTH:
            raise PlanError(f"Step {number} exceeds the line length limit")
        match = _LINE.fullmatch(line)
        if not match or match.group(1) != str(number):
            raise PlanError(f"Step {number} must be numbered and initially marked [ ]")
        fields = [part.strip() for part in match.group(2).split("|")]
        if len(fields) != 6:
            raise PlanError(f"Step {number} must have exactly six fields")
        step_id, description, *named = fields
        if not _ID.fullmatch(step_id) or step_id in seen:
            raise PlanError(f"Invalid or duplicate step ID: {step_id!r}")
        if not description:
            raise PlanError(f"Step {step_id} has no objective")
        values = []
        for key, field in zip(("tools", "input", "done", "requires"), named):
            prefix = key + "="
            if not field.startswith(prefix) or not field[len(prefix):].strip():
                raise PlanError(f"Step {step_id} requires a nonempty {key} field")
            values.append(field[len(prefix):].strip())
        tools = _names(values[0])
        if set(tools) - allowed:
            raise PlanError(f"Step {step_id} names a tool outside the allowlist")
        deps = _names(values[3], allow_empty=True)
        if set(deps) - seen:
            raise PlanError(f"Step {step_id} has a missing or forward dependency")
        specs.append(StepSpec(step_id, description, tools, values[1], values[2], deps))
        seen.add(step_id)
    return tuple(specs)


class PlanState:
    """Maintain an immutable public view of mutable execution state.

    The global executor still owns tool/step budgets. This class bounds
    consecutive attempts without progress, not the number of successful reads.
    """

    def __init__(self, markdown: str, *, allowed_tools: Iterable[str]):
        specs = parse_plan(markdown, allowed_tools=allowed_tools)
        self._steps = {spec.step_id: StepState(spec) for spec in specs}

    @property
    def steps(self) -> tuple[StepState, ...]:
        return tuple(self._steps.values())

    def get(self, step_id: str) -> StepState:
        try:
            return self._steps[step_id]
        except KeyError as exc:
            raise PlanError(f"Unknown step: {step_id!r}") from exc

    def ready(self) -> tuple[StepState, ...]:
        return tuple(step for step in self.steps
                     if step.status is StepStatus.PENDING
                     and all(self.get(dep).status is StepStatus.COMPLETE
                             for dep in step.spec.dependencies))

    def blocked(self) -> tuple[StepState, ...]:
        """Pending steps transitively blocked by a failed prerequisite."""
        failed = {step.spec.step_id for step in self.steps
                  if step.status is StepStatus.FAILED}
        blocked: list[StepState] = []
        for step in self.steps:
            if step.status is StepStatus.PENDING and failed.intersection(step.spec.dependencies):
                blocked.append(step)
                failed.add(step.spec.step_id)
        return tuple(blocked)

    @property
    def complete(self) -> bool:
        return all(step.status is StepStatus.COMPLETE for step in self.steps)

    @property
    def needs_revision(self) -> bool:
        return any(step.status is StepStatus.FAILED for step in self.steps)

    def observe(self, step_id: str, *, progress: bool, complete: bool = False,
                evidence: str, permanent_failure: bool = False,
                failure_reason: str | None = None) -> StepState:
        """Record a trusted executor observation for a ready step.

        `progress` means new, validated progress toward the criterion, not an
        HTTP success or a model assertion. `complete` means the criterion was
        independently evaluated by runtime code. Failed steps cannot be retried
        in this state; future plan revision must explicitly handle them.
        """
        old = self.get(step_id)
        if old not in self.ready():
            raise PlanError(f"Step {step_id} is terminal or has unmet dependencies")
        if not all(type(flag) is bool for flag in (progress, complete, permanent_failure)):
            raise PlanError("Observation flags must be booleans")
        if complete and (not progress or permanent_failure):
            raise PlanError("Completion requires verified progress and no permanent failure")
        if permanent_failure and progress:
            raise PlanError("Permanent failure cannot also be progress")
        if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > MAX_EVIDENCE_LENGTH:
            raise PlanError("Observation requires a bounded, nonempty evidence summary")
        if failure_reason is not None and (not isinstance(failure_reason, str) or not failure_reason.strip()
                                           or len(failure_reason) > MAX_EVIDENCE_LENGTH):
            raise PlanError("Failure reason must be a bounded, nonempty string")
        if permanent_failure and not failure_reason:
            raise PlanError("Permanent failure requires a reason")
        if progress and failure_reason:
            raise PlanError("Progress must not carry a failure reason")
        misses = 0 if progress else old.no_progress + 1
        status = (StepStatus.COMPLETE if complete else StepStatus.FAILED
                  if permanent_failure or misses >= MAX_NO_PROGRESS else StepStatus.PENDING)
        updated = replace(old, status=status, attempts=old.attempts + 1,
                          no_progress=misses, evidence=old.evidence + (evidence,),
                          failure_reason=(failure_reason or "no_progress_limit")
                          if status is StepStatus.FAILED else None)
        self._steps[step_id] = updated
        return updated

    def replace_failed(self, step_id: str, replacement: StepSpec,
                       *, allowed_tools: Iterable[str]) -> PlanState:
        """Return a validated successor plan, preserving completed state.

        Failed work stays in the previous plan/trace. The replacement must
        retain the tool allowlist and prerequisites, and use a fresh ID.
        Only untouched downstream objectives may have dependencies rewired.
        """
        old = self.get(step_id)
        if old.status is not StepStatus.FAILED:
            raise PlanError("Only a failed objective may be replaced")
        if replacement.step_id in self._steps:
            raise PlanError("Replacement requires a fresh ID")
        if (set(replacement.tools) != set(old.spec.tools)
                or replacement.dependencies != old.spec.dependencies
                or replacement.completion != old.spec.completion):
            raise PlanError("Revision must preserve tools, prerequisites and completion criterion")
        specs = []
        retained = {}
        for item in self.steps:
            spec = item.spec
            if spec.step_id == step_id:
                specs.append(replacement)
                continue
            if step_id in spec.dependencies:
                if item.status is not StepStatus.PENDING or item.attempts:
                    raise PlanError("Cannot rewire a previously executed objective")
                spec = replace(spec, dependencies=tuple(
                    replacement.step_id if dep == step_id else dep
                    for dep in spec.dependencies), inputs=re.sub(
                        r"(?<![a-zA-Z0-9_])" + re.escape(step_id) + r"(?![a-zA-Z0-9_])",
                        replacement.step_id, spec.inputs))
            specs.append(spec)
            retained[spec.step_id] = replace(item, spec=spec)
        markdown = "\n".join(
            f"{n}. [ ] {spec.step_id} | {spec.description} | "
            f"tools={','.join(spec.tools)} | input={spec.inputs} | done={spec.completion} | "
            f"requires={','.join(spec.dependencies) or '-'}"
            for n, spec in enumerate(specs, 1))
        successor = PlanState(markdown, allowed_tools=allowed_tools)
        for key, item in retained.items():
            successor._steps[key] = item
        return successor

    def render(self) -> str:
        """Render authoritative statuses. Never insert raw provider evidence."""
        lines = []
        for n, state in enumerate(self.steps, 1):
            s = state.spec
            lines.append(f"{n}. [{state.status.value}] {s.step_id} | {s.description} | "
                         f"tools={','.join(s.tools)} | input={s.inputs} | done={s.completion} | "
                         f"requires={','.join(s.dependencies) or '-'}")
        return "\n".join(lines)
