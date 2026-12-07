"""Supervisor and bounded choose-act-observe runner; no account mutations."""
from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from .checkpoints import BudgetExceeded, CheckpointError, Checkpoints
from .messages import (Action, CurationInput, CurationMessage, MatchingInput,
                       MESSAGES, Request, ResearchInput)

STAGES = ("research", "matching", "curation")
ALLOWED = {
    "research": frozenset({"wikipedia_music_on_this_day", "wikipedia_summary"}),
    "matching": frozenset({"musicbrainz_search_artists", "musicbrainz_get_artist_recordings",
                           "musicbrainz_lookup_recording", "verify_recordings"}),
    # Configured-account statistics only; no arbitrary user or write tools.
    "curation": frozenset({"listenbrainz_top_artists", "musicbrainz_lookup_artist"}),
}


class PolicyViolation(Exception):
    pass


class RejectedMessage(Exception):
    pass


class StageAgent(Protocol):
    """Each stage implements its own decision policy and isolated mutable state.

    Agents must not perform provider calls themselves; all tool calls pass
    through the supervisor. Model selection belongs in choose().
    """
    def start(self, message: BaseModel) -> Any: ...
    def choose(self, state: Any) -> Action | None: ...
    def observe(self, state: Any, action: Action, result: dict) -> None: ...
    def finish(self, state: Any) -> BaseModel: ...


@dataclass(frozen=True)
class PipelineResult:
    run_id: str
    status: str
    steps: int
    completed: tuple[str, ...]
    messages: dict[str, BaseModel]
    error_stage: str | None = None


class Pipeline:
    def __init__(self, *, store: Checkpoints, registry, agents: dict[str, StageAgent], trace):
        if not {"research", "matching"} <= agents.keys() or not agents.keys() <= set(STAGES):
            raise ValueError("research and matching agents are required")
        self.store, self.registry, self.agents, self.trace = store, registry, agents, trace
        self.tool_log = []

    def _emit(self, event, run_id, stage, **fields):
        # Intentionally no request, tool arguments, message body, scope, or exceptions.
        self.trace.emit(event, run_id=run_id, agent=stage, stage=stage, **fields)

    def _validate(self, req, stage, value, previous, *, direction):
        try:
            model = MESSAGES[stage]
            raw = value if isinstance(value, str) else value.model_dump_json()
            # A defaulted version/stage may not silently accept a missing wire field.
            import json
            obj = json.loads(raw)
            if type(obj.get("version")) is not int or obj["version"] != 1 or obj.get("stage") != stage:
                raise ValueError("invalid message header")
            msg = model.model_validate_json(raw)
            if msg.run_id != req.run_id:
                raise ValueError("wrong run")
            if stage == "research":
                if any((e.event_date.month, e.event_date.day) != (req.month, req.day) or e.kind not in req.kinds
                       for e in (*msg.events, *(c.event for c in msg.candidates))):
                    raise ValueError("wrong event date")
            elif stage == "matching":
                research = previous["research"]
                candidates = {c.event for c in research.candidates}
                for match in msg.matches:
                    if match.event not in research.events and not (match.structured_date and match.event in candidates):
                        raise ValueError("recording refers to unknown or uncertified event")
                    if match.structured_date and match.event not in candidates:
                        raise ValueError("structured date lacks a source-bound candidate")
                    if match.band_mbid is not None and not req.playlist:
                        raise ValueError("band association requires playlist intent")
                if not req.playlist and len({m.artist_mbid for m in msg.matches}) != len(msg.matches):
                    raise ValueError("duplicate artist in event-pair request")
            else:
                known = {m.recording_mbid for m in previous["matching"].matches}
                if not set(msg.recording_mbids) <= known or len(msg.recording_mbids) > req.count:
                    raise ValueError("curation introduced unknown/excess recordings")
                if req.personalized == (msg.personalization == "not_requested"):
                    raise ValueError("inconsistent personalization status")
        except (ValidationError, ValueError, TypeError, AttributeError, KeyError) as exc:
            self._emit("agent_msg", req.run_id, stage, direction=direction,
                       status="rejected", error_type=type(exc).__name__)
            raise RejectedMessage("invalid stage message") from None
        self._emit("agent_msg", req.run_id, stage, direction=direction, status="accepted", version=1)
        return msg

    def _input(self, req, stage, previous):
        if stage == "research":
            message = ResearchInput(request=req)
        elif stage == "matching":
            message = MatchingInput(request=req, research=previous["research"])
        else:
            message = CurationInput(request=req, matching=previous["matching"])
        received = type(message).model_validate_json(message.model_dump_json())
        self._emit("agent_msg", req.run_id, stage, direction="receive_input", status="accepted", version=1)
        return received

    def _loop(self, scope, req, stage, previous):
        agent = self.agents[stage]
        state = agent.start(self._input(req, stage, previous))
        while True:
            # Persist charge BEFORE decision: interruption never restores budget.
            self.store.charge(scope, req.run_id)
            action = agent.choose(state)
            self._emit("agent_step", req.run_id, stage, phase="choose")
            if action is None:
                return agent.finish(state)
            action = Action.model_validate(action.model_dump() if isinstance(action, Action) else action)
            if action.tool not in ALLOWED[stage]:
                raise PolicyViolation("stage tool not allowed")
            if not self.registry.metadata(action.tool).read_only:
                raise PolicyViolation("write-capable tool prohibited")
            self.store.charge_tool(scope, req.run_id)
            self._emit("agent_step", req.run_id, stage, phase="act", tool=action.tool)
            started = monotonic()
            from trace_scope import trace_scope
            with trace_scope(run_id=req.run_id, agent=stage, stage=stage):
                observation = self.registry.execute_tool(action.tool, action.arguments)
            # Keep only ephemeral observation logs; listening data never goes to a model or trace.
            private = stage == "curation" or action.tool.startswith("listenbrainz_")
            logged = {"ok": observation.get("ok") is True}
            if not logged["ok"]:
                logged["error_category"] = observation.get("error_category", "fatal")
            self.tool_log.append({"tool": action.tool, "arguments": {} if private else dict(action.arguments),
                                  "result": logged})
            self._emit("tool_call", req.run_id, stage, tool=action.tool,
                       status="ok" if logged["ok"] else "error", elapsed_ms=round((monotonic()-started)*1000,3))
            agent.observe(state, action, observation)
            self._emit("agent_step", req.run_id, stage, phase="observe", tool=action.tool)

    def start(self, scope, request: Request, *, max_steps=25, max_tool_calls=None, account_binding=None, on_started=None):
        with self.store.exclusive():
            request = Request.model_validate_json(request.model_dump_json())
            self.store.create(scope, request, max_steps, max_tool_calls=max_tool_calls, account_binding=account_binding)
            if on_started is not None:
                on_started(request.run_id)
            return self._run(scope, request.run_id, resumed=False)

    def resume(self, scope, run_id, *, account_binding=None):
        with self.store.exclusive():
            _, _, binding = self.store.run_settings(scope, run_id)
            if binding != account_binding:
                raise CheckpointError("configured account or run configuration changed")
            return self._run(scope, run_id, resumed=True)

    def _run(self, scope, run_id, *, resumed):
        self.tool_log.clear()
        req, _, _ = self.store.load(scope, run_id)
        saved = self.store.stages(scope, run_id)
        messages = {}
        degraded = False

        def result(status, error_stage=None):
            _, _, steps = self.store.load(scope, run_id)
            self._emit("pipeline_outcome", run_id, error_stage or "supervisor", status=status, steps=steps,
                       tool_calls=self.store.run_settings(scope, run_id)[1])
            return PipelineResult(run_id, status, steps, tuple(messages), dict(messages), error_stage)

        if resumed:
            self._emit("resume", run_id, next((s for s in STAGES if s not in saved), "supervisor"),
                       completed_count=len(saved))
        if set(saved) != set(STAGES[:len(saved)]):
            self._emit("checkpoint", run_id, "supervisor", status="rejected")
            return result("stuck", "supervisor")
        for stage in STAGES:
            if stage in saved:
                raw, partial = saved[stage]
                try:
                    messages[stage] = self._validate(req, stage, raw, messages, direction="receive_checkpoint")
                except RejectedMessage:
                    return result("stuck", stage)
                degraded |= partial
                continue
            partial = False
            try:
                if stage == "curation" and stage not in self.agents:
                    raise LookupError("optional agent unavailable")
                raw = self._loop(scope, req, stage, messages)
                msg = self._validate(req, stage, raw, messages, direction="send")
            except BudgetExceeded:
                return result("budget_exceeded", stage)
            except PolicyViolation:
                self._emit("agent_error", run_id, stage, status="policy_halt")
                return result("policy_halt", stage)
            except Exception as exc:
                self._emit("agent_error", run_id, stage, status="error", error_type=type(exc).__name__)
                if stage != "curation":
                    return result("stuck", stage)
                # Optional failure never fabricates personalization or new IDs.
                partial = True
                msg = CurationMessage(run_id=run_id,
                    recording_mbids=tuple(m.recording_mbid for m in messages["matching"].matches[:req.count]),
                    personalization="unavailable" if req.personalized else "not_requested")
                msg = self._validate(req, stage, msg, messages, direction="send_fallback")
            # Checkpoint exact validated wire output BEFORE advancing downstream.
            self.store.save(scope, run_id, stage, msg.model_dump_json(), degraded=partial)
            self._emit("checkpoint", run_id, stage, status="completed", degraded=partial)
            messages[stage] = self._validate(req, stage, msg.model_dump_json(), messages, direction="receive")
            degraded |= partial
        curated = messages["curation"]
        enough = len(curated.recording_mbids) >= req.count
        personalized = not req.personalized or curated.personalization == "applied"
        return result("answered" if enough and personalized and not degraded else "answered_low_confidence")
