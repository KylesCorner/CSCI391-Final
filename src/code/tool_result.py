"""Rewrite tool-result contract; compare with the midterm before claiming parity."""
from typing import Any, Literal, TypedDict, NotRequired

ErrorCategory = Literal["input", "transient", "fatal"]


class ToolResult(TypedDict):
    ok: bool
    tool: str
    data: NotRequired[Any]
    error: NotRequired[str]
    error_category: NotRequired[ErrorCategory]


class ToolFailure(RuntimeError):
    def __init__(self, message: str, category: ErrorCategory = "fatal"):
        super().__init__(message)
        self.category = category


def failure(tool: str, exc: Exception) -> ToolResult:
    category = getattr(exc, "category", "input" if isinstance(exc, (TypeError, ValueError)) else "fatal")
    return {"ok": False, "tool": tool, "error": str(exc), "error_category": category}
