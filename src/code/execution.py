"""Shared execution contracts for ReAct and future planning strategies."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable, Literal, Protocol


class RunStatus(StrEnum):
    ANSWERED = "answered"
    LOW_CONFIDENCE = "answered_low_confidence"
    STUCK = "stuck"
    BUDGET_EXCEEDED = "budget_exceeded"
    POLICY_HALT = "policy_halt"


class PolicyHalt(RuntimeError):
    """An executor/approval policy stopped this run, not a model decision."""


@dataclass
class AgentResult:
    answer: str
    steps: int
    used_openai: bool = False
    tool_log: list[dict[str, Any]] = field(default_factory=list)
    status: RunStatus = RunStatus.ANSWERED
    confidence: Literal["high", "medium", "low"] = "medium"
    sources: list[str] = field(default_factory=list)

    @property
    def final_answer(self) -> dict[str, Any]:
        return {"status": self.status.value, "answer": self.answer,
                "confidence": self.confidence, "sources": list(self.sources)}


@dataclass
class LoopContext:
    # The chat callback receives provider-neutral schemas; the composition layer
    # adapts them for its provider. The engine neither creates nor closes clients.
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    chat: Callable[..., dict[str, Any]]
    execute_tool: Callable[[str, dict[str, Any]], dict[str, Any]]
    max_steps: int = 12
    max_tool_calls: int = 16
    trace: Any = None
    cacheable_tools: frozenset[str] = frozenset()
    # Optional composition hook: broaden schemas without restarting the run,
    # executing actions, discovering servers or relaxing authorization.
    recover_tools: Callable[[], list[dict[str, Any]]] | None = None

    def __post_init__(self):
        for value in (self.max_steps, self.max_tool_calls):
            if type(value) is not int or value < 1:
                raise ValueError("Execution budgets must be positive integers")


class ExecutionLoop(Protocol):
    def run(self, context: LoopContext) -> AgentResult:
        """Execute one user turn, updating context.messages in place."""
        ...
