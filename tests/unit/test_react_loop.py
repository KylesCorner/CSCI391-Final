"""Disconnected tests of execution strategy, budgets and loop-owned outcomes."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/code"))
from execution import LoopContext, PolicyHalt, RunStatus
from react_loop import ReActLoop
from tracing import Trace

SCHEMA = {"name": "search", "description": "Fixture read",
          "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}


def call(name="search", **arguments):
    return {"function": {"name": name, "arguments": arguments}}


def final(**overrides):
    arguments = {"status": "answered", "answer": "Found evidence.",
                 "confidence": "high", "sources": ["https://example.org/evidence"]}
    arguments.update(overrides)
    return {"tool_calls": [call("final_answer", **arguments)]}


class Model:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, messages, *, tools):
        self.requests.append(([dict(message) for message in messages], tools))
        return {"message": self.replies.pop(0)}


def context(model, **options):
    return LoopContext(
        messages=[{"role": "system", "content": "Fixture rules"}, {"role": "user", "content": "Find evidence"}],
        tools=[SCHEMA], chat=model, execute_tool=options.pop("execute_tool", lambda name, args:
            {"ok": True, "tool": name, "data": {"query": args.get("query")}}),
        **options,
    )


def test_multiple_observations_and_structured_final_trace(tmp_path):
    model = Model({"tool_calls": [call(query="first")]},
                  {"tool_calls": [call(query="refined")]}, final())
    trace = Trace(tmp_path)
    result = ReActLoop().run(context(model, trace=trace))
    assert result.steps == 3
    assert result.status == RunStatus.ANSWERED
    assert result.final_answer == {"status": "answered", "answer": "Found evidence.",
                                   "confidence": "high", "sources": ["https://example.org/evidence"]}
    assert "first" in model.requests[1][0][-1]["content"]
    assert "refined" in model.requests[2][0][-1]["content"]
    assert all("final_answer" in {tool["name"] for tool in tools} for _, tools in model.requests)
    events = [json.loads(line) for line in trace.path.read_text().splitlines()]
    assert [event["event"] for event in events].count("llm_call") == 3
    assert events[-1]["event"] == "final"
    assert events[-1]["status"] == "answered"
    assert "first" not in trace.path.read_text()


def test_default_is_twelve_steps_without_hidden_final_model_call():
    model = Model(*[{"tool_calls": [call(query=str(i))]} for i in range(12)])
    result = ReActLoop().run(context(model))
    assert result.status == RunStatus.BUDGET_EXCEEDED
    assert result.steps == len(model.requests) == 12


def test_step_override_and_no_cloud_or_extra_synthesis():
    model = Model({"tool_calls": [call(query="one")]})
    result = ReActLoop().run(context(model, max_steps=1))
    assert result.status == RunStatus.BUDGET_EXCEEDED
    assert result.steps == 1
    assert len(model.requests) == 1


def test_batched_calls_never_execute_past_tool_budget():
    executed = []
    model = Model({"tool_calls": [call(query="one"), call(query="two"), call(query="three")]})

    def execute(name, args):
        executed.append(args["query"])
        return {"ok": True, "data": {}}

    result = ReActLoop().run(context(model, max_tool_calls=1, execute_tool=execute))
    assert executed == ["one"]
    assert result.status == RunStatus.BUDGET_EXCEEDED
    assert len(result.tool_log) == 3  # Every batched call gets an observation.


@pytest.mark.parametrize("claimed", ["answered", "policy_halt", "budget_exceeded", "stuck"])
def test_model_cannot_control_budget_or_policy_status(claimed):
    result = ReActLoop().run(context(Model(final(status=claimed))))
    expected = RunStatus.ANSWERED if claimed == "answered" else RunStatus.LOW_CONFIDENCE
    assert result.status == expected


def test_policy_halt_is_owned_by_executor_and_blocks_remaining_actions():
    executed = []

    def policy(name, args):
        executed.append(name)
        raise PolicyHalt("internal policy detail")

    model = Model({"tool_calls": [call(query="one"), call(query="two")]})
    result = ReActLoop().run(context(model, execute_tool=policy))
    assert result.status == RunStatus.POLICY_HALT
    assert executed == ["search"]
    assert result.confidence == "low"
    assert "internal policy detail" not in result.answer


def test_three_identical_actions_are_stuck_and_only_opted_in_reads_are_cached():
    executed = []

    def execute(name, args):
        executed.append(name)
        return {"ok": True, "data": {}}

    model = Model(*[{"tool_calls": [call(query="same")]} for _ in range(3)])
    result = ReActLoop().run(context(model, execute_tool=execute, cacheable_tools=frozenset({"search"})))
    assert result.status == RunStatus.STUCK
    assert result.steps == 3
    assert executed == ["search"]


def test_failed_reads_are_not_cached_and_recovered_final_is_low_confidence():
    executed = []

    def execute(name, args):
        executed.append(name)
        return {"ok": len(executed) > 1, "data": {}}

    model = Model({"tool_calls": [call(query="same")]},
                  {"tool_calls": [call(query="same")]}, final())
    result = ReActLoop().run(context(model, execute_tool=execute, cacheable_tools=frozenset({"search"})))
    assert len(executed) == 2
    assert result.status == RunStatus.LOW_CONFIDENCE
    assert result.confidence == "low"


def test_invalid_control_arguments_allow_recovery():
    model = Model(final(sources="not a list"), final())
    result = ReActLoop().run(context(model))
    assert not result.tool_log[0]["result"]["ok"]
    assert result.tool_log[1]["result"]["ok"]
    # A corrected final-answer schema is not a provider/evidence failure.
    assert result.status == RunStatus.ANSWERED
    assert result.confidence == "high"
    assert result.sources == ["https://example.org/evidence"]
    assert result.steps == 2


def test_final_answer_cannot_share_a_batch_with_unobserved_actions():
    model = Model({"tool_calls": [call(query="one"), final()["tool_calls"][0]]}, final())
    result = ReActLoop().run(context(model))
    assert not result.tool_log[1]["result"]["ok"]
    assert result.steps == 2


@pytest.mark.parametrize("reply", [{"content": ""}, {"tool_calls": "invalid"}, "invalid"])
def test_empty_or_malformed_model_reply_is_stuck(reply):
    result = ReActLoop().run(context(Model(reply)))
    assert result.status == RunStatus.STUCK


@pytest.mark.parametrize("budget", [0, -1, True, 1.5])
def test_invalid_budget_is_rejected(budget):
    with pytest.raises(ValueError):
        context(Model(), max_steps=budget)


def test_one_empty_response_recovers_within_step_budget_and_logs_no_content(tmp_path):
    model = Model({"content": ""}, {"tool_calls": [call(query="recovered")]}, final())
    trace = Trace(tmp_path)
    result = ReActLoop().run(context(model, trace=trace))
    assert result.steps == 3
    assert result.status == RunStatus.LOW_CONFIDENCE
    assert len(result.tool_log) == 2
    events = [json.loads(line) for line in trace.path.read_text().splitlines()]
    recovery = [event for event in events if event["event"] == "route_recovery"]
    assert len(recovery) == 1
    assert recovery[0]["reason"] == "empty_response"
    calls = [event for event in events if event["event"] == "llm_call"]
    assert calls[0]["response_type"] == "empty"
    assert calls[0]["content_chars"] == 0
    assert "recovered" not in trace.path.read_text()


def test_second_empty_response_stops_without_third_call():
    model = Model({"content": ""}, {"content": ""}, final())
    result = ReActLoop().run(context(model))
    assert result.status == RunStatus.STUCK
    assert result.steps == len(model.requests) == 2
    assert not result.tool_log


def test_empty_and_unavailable_signals_share_one_recovery_allowance():
    expansions = []
    model = Model({"tool_calls": [call("unknown")]}, {"content": ""}, final())
    result = ReActLoop().run(context(model,
        recover_tools=lambda: expansions.append(True) or [SCHEMA]))
    assert expansions == [True]
    assert result.status == RunStatus.STUCK
    assert result.steps == len(model.requests) == 2


def test_empty_response_cannot_add_call_after_last_step():
    model = Model({"content": ""}, final())
    result = ReActLoop().run(context(model, max_steps=1))
    assert result.status == RunStatus.BUDGET_EXCEEDED
    assert len(model.requests) == 1


def test_unavailable_tool_is_not_executed_until_readvertised_and_requested_again():
    dispatched, recoveries = [], []
    hidden = {**SCHEMA, "name": "hidden_read"}
    model = Model({"tool_calls": [call("hidden_read", query="one")]},
                  {"tool_calls": [call("hidden_read", query="one")]}, final())

    def expand():
        recoveries.append(True)
        return [SCHEMA, hidden]

    def execute(name, args):
        dispatched.append(name)
        return {"ok": True, "data": {}}

    result = ReActLoop().run(context(model, recover_tools=expand, execute_tool=execute))
    assert dispatched == ["hidden_read"]
    assert recoveries == [True]
    assert not result.tool_log[0]["result"]["ok"]
    assert "hidden_read" not in {spec["name"] for spec in model.requests[0][1]}
    assert "hidden_read" in {spec["name"] for spec in model.requests[1][1]}


def test_recovery_never_replays_prior_actions():
    dispatched = []
    model = Model({"tool_calls": [call(query="one")]}, {"content": ""}, final())
    result = ReActLoop().run(context(model, execute_tool=lambda name, args:
        dispatched.append(name) or {"ok": True, "data": {}}))
    assert dispatched == ["search"]
    assert result.steps == 3


def test_unavailable_tool_at_budget_does_not_expand_or_call_model():
    expansions = []
    model = Model({"tool_calls": [call("hidden")]}, final())
    result = ReActLoop().run(context(model, max_tool_calls=1,
        recover_tools=lambda: expansions.append(True) or [SCHEMA]))
    assert result.status == RunStatus.BUDGET_EXCEEDED
    assert expansions == []
    assert len(model.requests) == 1


def test_failed_expansion_is_bounded_and_does_not_expose_exception(tmp_path):
    def fail():
        raise RuntimeError("private provider detail")

    model = Model({"content": ""})
    trace = Trace(tmp_path)
    result = ReActLoop().run(context(model, recover_tools=fail, trace=trace))
    assert result.status == RunStatus.STUCK
    assert len(model.requests) == 1
    assert "private provider detail" not in trace.path.read_text()
