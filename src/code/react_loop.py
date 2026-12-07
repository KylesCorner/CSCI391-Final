"""Bounded choose → act → observe loop; no provider, catalog or memory clients."""
from __future__ import annotations

import json
import time
from typing import Any

from execution import AgentResult, LoopContext, PolicyHalt, RunStatus
from tracing import sanitized_arguments, result_summary, untrusted_context
from tool_result import bounded_result, failure
from recovery_evidence import RecoveryEvidence


FINAL_ANSWER_TOOL = {
    "name": "final_answer",
    "description": "Finish with an answer, confidence and source URLs/MBIDs. "
                   "Do not use this when more evidence is needed and tools remain. "
                   "The executor owns the actual termination status.",
    "parameters": {
        "type": "object",
        "properties": {
            "status": {"type": "string", "enum": [status.value for status in RunStatus]},
            "answer": {"type": "string"},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "sources": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["status", "answer", "confidence", "sources"],
        "additionalProperties": False,
    },
}


def _arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    if not isinstance(raw, dict):
        raise ValueError("Tool arguments must be a JSON object")
    return raw


def _final(arguments):
    if set(arguments) != {"status", "answer", "confidence", "sources"}:
        raise ValueError("final_answer requires status, answer, confidence and sources")
    if arguments["status"] not in {status.value for status in RunStatus}:
        raise ValueError("Invalid final status")
    if not isinstance(arguments["answer"], str) or not arguments["answer"].strip():
        raise ValueError("Final answer must be nonempty")
    if arguments["confidence"] not in ("high", "medium", "low"):
        raise ValueError("Invalid confidence")
    if not isinstance(arguments["sources"], list) or any(
        not isinstance(source, str) or not source.strip() for source in arguments["sources"]
    ):
        raise ValueError("Sources must be a list of nonempty strings")
    return arguments


class ReActLoop:
    def run(self, context: LoopContext) -> AgentResult:
        schemas = [spec for spec in context.tools if spec["name"] != "final_answer"]
        schemas.append(FINAL_ANSWER_TOOL)
        allowed = {spec["name"] for spec in schemas}
        log = []
        cache = {}
        last_action = None
        repeated = 0
        calls_used = 0
        had_error = False
        recovery_evidence = RecoveryEvidence()
        recovery_used = False
        pending_final_schema_error = False

        def emit(event, **fields):
            if context.trace is not None:
                context.trace.emit(event, **fields)

        def recover(reason, step):
            nonlocal recovery_used, schemas, allowed
            if recovery_used or step >= context.max_steps:
                return False
            recovery_used = True
            previous = allowed
            if context.recover_tools is not None:
                try:
                    expanded = context.recover_tools()
                    schemas = [spec for spec in expanded if spec["name"] != "final_answer"]
                    schemas.append(FINAL_ANSWER_TOOL)
                    allowed = {spec["name"] for spec in schemas}
                except Exception:
                    emit("route_recovery", step=step, reason=reason, attempt=1, status="error")
                    return False
            context.messages.append({"role": "system", "content":
                "Execution notice: the previous response was empty or requested a tool outside "
                "the selected route. Reconsider the original user request using the currently "
                "available tools. Call a suitable tool, ask for missing information, or answer "
                "honestly about limitations. Do not replay completed actions. All original "
                "approval and safety rules still apply. This is the only recovery attempt."})
            emit("route_recovery", step=step, reason=reason, attempt=1, status="ok",
                 expanded=bool(allowed - previous), tools=sorted(allowed))
            return True

        def finish(answer, step, status, confidence="low", sources=None):
            result = AgentResult(answer=answer.strip(), steps=step, tool_log=log,
                                 status=status, confidence=confidence, sources=sources or [])
            if (not context.messages or context.messages[-1].get("role") != "assistant"
                    or context.messages[-1].get("tool_calls")
                    or context.messages[-1].get("content") != result.answer):
                context.messages.append({"role": "assistant", "content": result.answer})
            emit("final", step=step, status=status.value, confidence=confidence,
                 source_count=len(result.sources), tool_calls=calls_used)
            return result

        for step in range(1, context.max_steps + 1):
            started = time.monotonic()
            try:
                response = context.chat(context.messages, tools=schemas)
                reply = response["message"]
                if not isinstance(reply, dict):
                    raise ValueError("Invalid assistant message")
                calls = reply.get("tool_calls") or []
                if not isinstance(calls, list):
                    raise ValueError("Invalid tool call list")
                content = reply.get("content") or ""
                if not isinstance(content, str):
                    raise ValueError("Invalid assistant content")
            except Exception as exc:
                error = failure("execution_model", exc, service="execution model", operation="generate")
                emit("llm_call", step=step, status="error",
                     error=error["error"], error_category=error["error_category"],
                     error_details=error.get("error_details", {}),
                     elapsed_ms=round((time.monotonic()-started)*1000, 3))
                previous = (" Earlier successful tool results remain in this conversation."
                            if any(row["result"].get("ok") for row in log) else "")
                return finish(f"The execution model could not continue: {error['error']}{previous}",
                              step, RunStatus.STUCK)
            emit("llm_call", step=step, status="ok",
                 requested_tools=[call.get("function", {}).get("name", "[malformed]")
                                  if isinstance(call, dict) and isinstance(call.get("function"), dict)
                                  else "[malformed]" for call in calls],
                 response_type="tool_calls" if calls else "text" if content.strip() else "empty",
                 content_chars=len(content.strip()),
                 elapsed_ms=round((time.monotonic()-started)*1000, 3))
            assistant = {"role": "assistant", "content": content}
            if calls:
                assistant["tool_calls"] = calls
            context.messages.append(assistant)

            if not calls:
                if not content.strip():
                    had_error = True
                    if recover("empty_response", step):
                        continue
                    if not recovery_used and step >= context.max_steps:
                        return finish("Step budget exhausted before response recovery.", step,
                                      RunStatus.BUDGET_EXCEEDED)
                    return finish("The model returned no answer or action.", step, RunStatus.STUCK)
                # Compatibility with models that return text instead of final_answer.
                low = had_error or recovery_evidence.unresolved or pending_final_schema_error
                status = RunStatus.LOW_CONFIDENCE if low else RunStatus.ANSWERED
                return finish(content, step, status, "low" if low else "medium")

            terminal = None
            stalled = False
            unavailable_tool = False
            for call in calls:
                name = ""
                arguments = {}
                cache_hit = False
                final_schema_error = False
                started = time.monotonic()
                try:
                    if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                        raise ValueError("Malformed tool call")
                    function = call["function"]
                    name = function.get("name", "")
                    if not isinstance(name, str):
                        name = ""
                        raise ValueError("Invalid tool name")
                    arguments = _arguments(function.get("arguments", {}))
                    if terminal is not None or calls_used >= context.max_tool_calls:
                        result = {"ok": False, "tool": name, "error": ("A preceding action ended the turn; this action was not executed"
                                  if terminal is not None else "Tool budget exhausted"),
                                  "error_category": "resource"}
                    else:
                        calls_used += 1
                        if name not in allowed:
                            unavailable_tool = True
                            result = {"ok": False, "tool": name,
                                      "error": "Tool is not available on this route",
                                      "error_category": "input"}
                        elif name == "final_answer":
                            if len(calls) != 1:
                                raise ValueError("Call final_answer alone after observing tool results")
                            # The executor owns termination status. Repair only the
                            # exact missing-status case; never invent answer/sources.
                            candidate = arguments
                            repaired = set(arguments) == {"answer", "confidence", "sources"}
                            if repaired:
                                candidate = {**arguments, "status": "answered"}
                            try:
                                final = _final(candidate)
                            except (ValueError, TypeError):
                                final_schema_error = True
                                raise
                            if repaired or pending_final_schema_error:
                                emit("final_schema_recovery", step=step,
                                     method="missing_status_default" if repaired else "corrected_call")
                            pending_final_schema_error = False
                            # Models cannot declare policy/budget/stall outcomes.
                            low = had_error or recovery_evidence.unresolved or final["confidence"] == "low" or final["status"] != "answered"
                            status = RunStatus.LOW_CONFIDENCE if low else RunStatus.ANSWERED
                            terminal = (final["answer"], status,
                                        "low" if low else final["confidence"], final["sources"])
                            result = {"ok": True, "tool": name, "data": {"status": status.value}}
                        else:
                            key = json.dumps([name, arguments], sort_keys=True)
                            repeated = repeated + 1 if key == last_action else 1
                            last_action = key
                            if key in cache:
                                result = cache[key]
                                cache_hit = True
                            else:
                                result = context.execute_tool(name, arguments)
                                if not isinstance(result, dict) or type(result.get("ok")) is not bool:
                                    raise ValueError("Executor returned an invalid tool result")
                                if result["ok"] and name in context.cacheable_tools:
                                    cache[key] = result
                            stalled = stalled or repeated >= 3
                except PolicyHalt:
                    result = {"ok": False, "tool": name, "error": "Execution policy halted the request",
                              "error_category": "fatal"}
                    terminal = ("The request was stopped by execution policy.",
                                RunStatus.POLICY_HALT, "low", [])
                except Exception as exc:
                    result = failure(name, exc)
                if final_schema_error:
                    pending_final_schema_error = True
                    emit("final_schema_error", step=step)
                else:
                    recovered = recovery_evidence.observe(name, arguments, result, cache_hit=cache_hit)
                    if recovered:
                        # A third identical attempt that genuinely recovered a
                        # failed read is progress, not a repeated-action stall.
                        if len(calls) == 1:
                            repeated, stalled = 0, False
                        emit("confidence_recovery", step=step, tool=name,
                             resolved_failures=len(recovered), reasons=sorted(set(recovered)),
                             unresolved=recovery_evidence.unresolved or had_error)
                if not result["ok"] and (result.get("error_details") or {}).get("outcome_unknown") is True:
                    # End immediately: a model cannot retry an uncertain mutation
                    # or claim success based on ambiguous transport evidence.
                    emit("write_outcome_unknown", step=step, tool=name, automatic_retry=False)
                    terminal = ("The write outcome is unknown. Inspect remote state before retrying.",
                                RunStatus.LOW_CONFIDENCE, "low", [])
                log.append({"tool": name, "arguments": arguments, "result": result})
                context.messages.append({"role": "tool", "tool_name": name,
                                         "content": untrusted_context(bounded_result(result))})
                emit("tool_call", step=step, tool=name if name in allowed else "[unavailable]",
                     arguments=sanitized_arguments(arguments, tool=name), status="ok" if result["ok"] else "error",
                     error_category=result.get("error_category"),
                     result_summary=result_summary(name, result), cache_hit=cache_hit,
                     elapsed_ms=round((time.monotonic()-started)*1000, 3))

            if terminal is not None:
                answer, status, confidence, sources = terminal
                return finish(answer, step, status, confidence, sources)
            if calls_used >= context.max_tool_calls:
                return finish("Tool-call budget exhausted; the request is incomplete.",
                              step, RunStatus.BUDGET_EXCEEDED)
            if unavailable_tool and context.recover_tools is not None:
                recover("unavailable_tool", step)
            if stalled:
                return finish("The same action repeated three times without progress.",
                              step, RunStatus.STUCK)

        return finish("Step budget exhausted; the request is incomplete.",
                      context.max_steps, RunStatus.BUDGET_EXCEEDED)
