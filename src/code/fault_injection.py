"""Deterministic offline-only faults. No real transports or remote mutations."""
from __future__ import annotations

from copy import deepcopy

import httpx

from provider_retry import RetryPolicy, read_json
from tool_result import ToolFailure, failure

READ_FAULTS = ("http-429", "http-503", "timeout", "malformed-response", "provider-unavailable")
FAULTS = (*READ_FAULTS, "invalid-tool-arguments")


class FaultController:
    """Inject once per runtime, into the first successful fixture read or final call.

    The permanent-unavailable fault fails every attempt of that one logical
    read. No real sleep: record the delay the production policy requested.
    """
    def __init__(self, fault, *, retries=True, trace=None):
        if fault not in FAULTS:
            raise ValueError("Unsupported offline fault")
        self.fault = fault
        self.policy = RetryPolicy(max_attempts=3 if retries else 1)
        self.trace = trace
        self.triggered = False
        self.attempts = 0
        self.delays = []

    def emit(self, event, **fields):
        if self.trace is not None:
            self.trace.emit(event, **fields)

    def apply_read(self, result, provider):
        if self.triggered or self.fault not in READ_FAULTS or not result.get("ok"):
            return result
        self.triggered = True
        name = result["tool"]

        def handle(request):
            self.attempts += 1
            inject = self.attempts == 1 or self.fault == "provider-unavailable"
            if not inject:
                return httpx.Response(200, json=result["data"])
            self.emit("fault_injected", fault=self.fault, provider=provider,
                      tool=name, attempt=self.attempts, synthetic=True)
            if self.fault == "http-429":
                return httpx.Response(429, headers={"Retry-After": "2"})
            if self.fault in {"http-503", "provider-unavailable"}:
                return httpx.Response(503)
            if self.fault == "timeout":
                raise httpx.ReadTimeout("synthetic timeout", request=request)
            return httpx.Response(200, content=b"not JSON")

        with httpx.Client(transport=httpx.MockTransport(handle), trust_env=False) as client:
            try:
                data = read_json(lambda: client.get("https://fixture.invalid/record"),
                                 provider=provider, trace=self.trace, policy=self.policy,
                                 sleep=self.delays.append, random_uniform=lambda _a, _b: 0,
                                 expected_type=dict)
                return {**result, "data": data}
            except ToolFailure as exc:
                return failure(name, exc)

    def apply_model(self, response):
        if self.triggered or self.fault != "invalid-tool-arguments":
            return response
        calls = response.get("message", {}).get("tool_calls") or []
        if len(calls) != 1:
            return response
        function = calls[0].get("function", {})
        if function.get("name") != "final_answer" or not isinstance(function.get("arguments"), dict):
            return response
        if "status" not in function["arguments"]:
            return response
        self.triggered = True
        changed = deepcopy(response)
        changed["message"]["tool_calls"][0]["function"]["arguments"].pop("status")
        self.emit("fault_injected", fault=self.fault, tool="final_answer",
                  removed_field="status", synthetic=True)
        return changed
