"""Controlled offline transport/executor ablation; never contacts a provider.

Runs actual read retry logic, actual ReActLoop and synthetic scripted fixtures.
The small verification dispatcher is a fixture, not the complete EncoreAgent.
For end-to-end acceptance use the documented CLI runs as well.
"""
from pathlib import Path
import json
import os
import sys

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "code"))

from brainz import BrainzTools, tool_definitions
from execution import LoopContext
from fault_injection import FaultController, READ_FAULTS
from react_loop import ReActLoop
from runtime_modes import CATALOG_PROMPT, RECORDING_ID, FixtureBrainz, ScriptedFixtureModel, _call
from tool_result import ToolFailure, failure


class Trace:
    def __init__(self):
        self.events = []

    def emit(self, event, **fields):
        self.events.append({"event": event, **fields})


def run_catalog(fault=None, retries=True):
    trace = Trace()
    controller = FaultController(fault, retries=retries, trace=trace) if fault else None
    brainz = FixtureBrainz(controller)
    model = ScriptedFixtureModel(controller)

    def execute(name, args):
        if name == "verify_recordings":
            verified, missing = [], []
            for mbid in args["recording_mbids"]:
                result = brainz.execute_tool("musicbrainz_lookup_recording", {"mbid": mbid})
                if result.get("ok") and result["data"].get("mbid") == mbid:
                    verified.append(result["data"])
                else:
                    missing.append(mbid)
            return {"ok": True, "tool": name, "data": {"recordings": verified,
                    "missing_mbids": missing, "all_verified": not missing}}
        return brainz.execute_tool(name, args)

    result = ReActLoop().run(LoopContext(messages=[{"role": "user", "content": CATALOG_PROMPT}],
        tools=[*tool_definitions(), {"name": "verify_recordings", "parameters": {"type": "object"}}],
        chat=model.chat, execute_tool=execute, trace=trace))
    return {"scenario": fault or "no-fault", "retries": retries, "status": result.status.value,
            "confidence": result.confidence, "steps": result.steps, "logical_tool_calls": len(result.tool_log),
            "injected_read_attempts": controller.attempts if controller else 0,
            "simulated_wait_s": sum(controller.delays) if controller else 0,
            "fault_triggered": bool(controller and controller.triggered),
            "recording_mbid_retained": RECORDING_ID in result.answer,
            "schema_recovered": any(e["event"] == "final_schema_recovery" for e in trace.events),
            "recovery_events": [e for e in trace.events if e["event"] in {"provider_retry", "provider_recovery", "fault_injected", "final_schema_recovery"}]}


def run_uncertain_write():
    """Real one-attempt write transport and executor, against MockTransport only.

    Does not create an agent, grant approval in offline mode, mutate SQLite, or
    send a real request. The second simulated write must never execute.
    """
    trace, writes = Trace(), []

    def handle(request):
        writes.append(request.method)
        trace.emit("fault_injected", fault="uncertain-write", synthetic=True, attempt=len(writes))
        raise httpx.ReadTimeout("synthetic write timeout", request=request)

    tools = object.__new__(BrainzTools)
    previous = os.environ.get("LISTENBRAINZ_TOKEN")
    try:
        os.environ["LISTENBRAINZ_TOKEN"] = "fixture-only-token"
        with httpx.Client(base_url="https://fixture.invalid/", transport=httpx.MockTransport(handle), trust_env=False) as client:
            tools._lb = client

            def execute(name, args):
                try:
                    data = tools.listenbrainz_post("playlist/create", {"playlist": {"title": "Fixture"}})
                    return {"ok": True, "tool": name, "data": data}
                except ToolFailure as exc:
                    return failure(name, exc)

            call = _call("create_playlist", {})["message"]["tool_calls"][0]
            result = ReActLoop().run(LoopContext(messages=[{"role": "user", "content": "Synthetic write test"}],
                tools=[{"name": "create_playlist", "parameters": {"type": "object"}}],
                chat=lambda *_a, **_kw: {"message": {"tool_calls": [call, call]}}, execute_tool=execute, trace=trace))
    finally:
        if previous is None:
            os.environ.pop("LISTENBRAINZ_TOKEN", None)
        else:
            os.environ["LISTENBRAINZ_TOKEN"] = previous
    return {"scenario": "uncertain-write", "status": result.status.value, "mock_post_attempts": len(writes),
            "duplicate_prevented": len(writes) == 1, "steps": result.steps,
            "recovery_events": [e for e in trace.events if e["event"] in {"fault_injected", "write_outcome_unknown"}]}


def main():
    cases = [run_catalog()]
    for fault in READ_FAULTS:
        cases.extend([run_catalog(fault, True), run_catalog(fault, False)])
    cases.extend([run_catalog("invalid-tool-arguments"), run_uncertain_write()])
    print(json.dumps({"method": "synthetic transport + scripted executor; not LLM performance or live latency",
                      "external_network_calls": 0, "cases": cases}, indent=2))


if __name__ == "__main__":
    main()
