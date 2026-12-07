"""Rewrite tool-result contract; compare with the midterm before claiming parity."""
from typing import Any, Literal, TypedDict, NotRequired
import json
import httpx

ErrorCategory = Literal["input", "transient", "resource", "fatal"]


class ToolResult(TypedDict):
    ok: bool
    tool: str
    data: NotRequired[Any]
    error: NotRequired[str]
    error_category: NotRequired[ErrorCategory]
    error_details: NotRequired[dict[str, Any]]


class ToolFailure(RuntimeError):
    def __init__(self, message: str, category: ErrorCategory = "fatal", *, details=None):
        super().__init__(message)
        self.category = category
        self.details = diagnostic_details(details or {})


def diagnostic_details(details: dict[str, Any]) -> dict[str, Any]:
    """Allow only bounded operational facts, never URLs, headers or payloads."""
    if not isinstance(details, dict):
        return {}
    allowed = {"service", "operation", "exception_type", "timeout_phase",
               "timeout_seconds", "attempt", "status_code", "outcome_unknown", "endpoint", "response_media"}
    return {key: value for key, value in details.items() if key in allowed
            and type(value) in (str, int, float, bool)
            and (not isinstance(value, str) or
                 len(value) <= 80 and "://" not in value and "\n" not in value)}


def request_failure(service: str, operation: str, exc: Exception, *,
                    timeout_seconds=None, attempt=1) -> ToolFailure:
    """Describe HTTP failures without ever echoing transport exception text."""
    details = {"service": service, "operation": operation,
               "exception_type": type(exc).__name__, "attempt": attempt}
    category: ErrorCategory = "transient"
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        details["status_code"] = status
        category = ("input" if status == 400 else "resource" if status == 404 else
                    "transient" if status in {408, 429, 500, 502, 503, 504} else "fatal")
        message = f"{service} {operation} returned HTTP {status}."
    elif isinstance(exc, httpx.TimeoutException):
        phase = next((name for kind, name in (
            (httpx.ConnectTimeout, "connect"), (httpx.ReadTimeout, "read"),
            (httpx.WriteTimeout, "write"), (httpx.PoolTimeout, "pool"))
            if isinstance(exc, kind)), "unknown")
        details["timeout_phase"] = phase
        if timeout_seconds is not None:
            details["timeout_seconds"] = timeout_seconds
        setting = f" (configured {phase} timeout: {timeout_seconds:g}s)" if timeout_seconds is not None else ""
        message = f"{service} {operation} timed out during {phase}{setting}."
    elif isinstance(exc, httpx.RequestError):
        message = f"{service} {operation} failed with {type(exc).__name__}."
    else:
        category = "fatal"
        message = f"{service} {operation} returned an invalid response."
    message += " This request failure does not establish a service outage or its cause."
    if operation == "write":
        uncertain = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code >= 500
        details["outcome_unknown"] = uncertain
        if uncertain:
            message += " Write outcome is unknown; inspect remote state before retrying."
    return ToolFailure(message, category, details=details)


def failure(tool: str, exc: Exception, *, service="tool", operation="execute") -> ToolResult:
    from tracing import scrub
    if isinstance(exc, httpx.HTTPError):
        exc = request_failure(service, operation, exc)
    category = getattr(exc, "category", "input" if isinstance(exc, (TypeError, ValueError)) else "fatal")
    message = str(exc) if isinstance(exc, (ToolFailure, ValueError, TypeError)) else f"{type(exc).__name__}: execution failed"
    result = {"ok": False, "tool": tool, "error": scrub(message), "error_category": category}
    if isinstance(exc, ToolFailure) and exc.details:
        result["error_details"] = scrub(exc.details)
    return result


def bounded_result(result: dict[str, Any], max_chars: int = 16000) -> dict[str, Any]:
    """Limit model context structurally, never by slicing serialized JSON."""
    truncated = False

    def trim(value):
        nonlocal truncated
        if isinstance(value, str):
            truncated |= len(value) > 2000
            return value[:2000]
        if isinstance(value, list):
            truncated |= len(value) > 25
            return [trim(item) for item in value[:25]]
        if isinstance(value, dict):
            truncated |= len(value) > 40
            return {key: trim(item) for key, item in list(value.items())[:40]}
        return value

    preview = trim(result)
    if len(json.dumps(preview, ensure_ascii=False)) > max_chars:
        return {"ok": result.get("ok", False), "tool": result.get("tool"),
                "error": str(result.get("error", ""))[:2000] if not result.get("ok") else None,
                **({"error_category": result.get("error_category"),
                    "error_details": diagnostic_details(result.get("error_details", {}))}
                   if not result.get("ok") else {}),
                "truncated": True,
                "message": "Response exceeds context budget. Request fewer records or a narrower query."}
    if truncated:
        preview["truncated"] = True
    return preview
