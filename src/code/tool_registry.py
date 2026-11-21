"""Provider-neutral tool registration and synchronous dispatch.

Handlers accept keyword arguments and return data (not result envelopes).
The registry owns no clients and does not perform retries or charge tracking.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Literal
from tool_result import ToolFailure
from execution import PolicyHalt


@dataclass(frozen=True)
class ToolMetadata:
    source: str
    cost: Literal["free", "paid", "unknown"] = "unknown"
    read_only: bool = True


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, tuple[dict[str, Any], Callable[..., Any], ToolMetadata]] = {}

    def register(
        self, schema: dict[str, Any], handler: Callable[..., Any], *,
        metadata: ToolMetadata,
    ) -> None:
        """Register a provider-neutral function schema and keyword handler."""
        name = schema.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Tool name must be nonempty text")
        if name in self._tools:
            raise ValueError(f"Duplicate tool name: {name}")
        if not callable(handler):
            raise TypeError("Tool handler must be callable")
        if not isinstance(schema.get("parameters"), dict):
            raise ValueError("Tool schema must include parameters")
        self._tools[name] = (deepcopy(schema), handler, metadata)

    def tool_definitions(self) -> list[dict[str, Any]]:
        """Return independent schema copies without registry metadata."""
        return [deepcopy(entry[0]) for entry in self._tools.values()]

    def metadata(self, name: str) -> ToolMetadata:
        return self._tools[name][2]

    def execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a registered handler with a consistent result envelope.

        Domain validation remains with handlers; schemas describe LLM inputs.
        Exceptions become tool failures; process cancellation still propagates.
        """
        if name not in self._tools:
            return {"ok": False, "tool": name, "error": "Unknown tool"}
        if not isinstance(arguments, dict):
            return {"ok": False, "tool": name, "error": "Tool arguments must be an object"}
        try:
            data = self._tools[name][1](**arguments)
            return {"ok": True, "tool": name, "data": data}
        except PolicyHalt:
            raise
        except Exception as exc:
            result = {"ok": False, "tool": name, "error": str(exc)}
            if isinstance(exc, ToolFailure):
                result["error_category"] = exc.category
            return result

    def register_group(
        self, schemas: list[dict[str, Any]],
        dispatcher: Callable[[str, dict[str, Any]], dict[str, Any]], *,
        metadata: ToolMetadata,
    ) -> None:
        """Adapt existing tool groups whose dispatchers return result envelopes."""
        names = [schema["name"] for schema in schemas]
        if len(set(names)) != len(names) or any(name in self._tools for name in names):
            raise ValueError("Duplicate tool name in group")

        def adapt(name: str) -> Callable[..., Any]:
            def handler(**arguments: Any) -> Any:
                result = dispatcher(name, arguments)
                if not result["ok"]:
                    if "error_category" in result:
                        raise ToolFailure(result["error"], result["error_category"])
                    raise RuntimeError(result["error"])
                return result["data"]
            return handler

        for schema in schemas:
            self.register(schema, adapt(schema["name"]), metadata=metadata)
