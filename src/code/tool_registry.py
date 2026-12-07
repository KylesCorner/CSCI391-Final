"""Provider-neutral tool registration and synchronous dispatch.

Handlers accept keyword arguments and return data (not result envelopes).
The registry owns no clients and does not perform retries or charge tracking.
"""
from __future__ import annotations

from copy import deepcopy
import json
from dataclasses import dataclass
from typing import Any, Callable, Literal
from tool_result import ToolFailure, failure
from execution import PolicyHalt
from jsonschema import Draft202012Validator, ValidationError


def _argument_guidance(error: ValidationError, schema: dict, arguments: dict) -> str:
    """Only describe declared schema constraints; never echo rejected values."""
    props = schema.get("properties", {})
    path = list(error.absolute_path)
    field = path[0] if path and path[0] in props else None
    rule = error.validator
    constraint = error.validator_value
    if rule == "required":
        missing = [key for key in error.schema.get("required", []) if key in props and key not in arguments]
        if missing:
            return "Missing required field(s): " + ", ".join(missing) + "."
    if rule == "additionalProperties":
        return "Remove undeclared fields; allowed fields: " + (", ".join(props) or "none") + "."
    if field:
        if rule in {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}:
            spec = props[field]
            if "minimum" in spec and "maximum" in spec:
                return f"{field} must be between {spec['minimum']} and {spec['maximum']} inclusive."
            return f"{field} must satisfy {rule}={constraint}."
        if rule == "type":
            return f"{field} must have type {json.dumps(constraint)}."
        if rule == "enum":
            return f"{field} must be one of {json.dumps(constraint)}."
        if rule in {"minItems", "maxItems", "minLength", "maxLength"}:
            return f"{field} must satisfy {rule}={constraint}."
    return "Correct the arguments to match the declared schema."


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

    def argument_error(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        """Validate without executing, so approval never precedes input checks."""
        if name not in self._tools:
            return failure(name, ValueError("Unknown tool"))
        if not isinstance(arguments, dict):
            return failure(name, ValueError("Tool arguments must be an object"))
        try:
            Draft202012Validator(self._tools[name][0]["parameters"]).validate(arguments)
        except ValidationError as exc:
            guidance = _argument_guidance(exc, self._tools[name][0]["parameters"], arguments)
            return {"ok": False, "tool": name, "error": "Invalid arguments; " + guidance,
                    "error_category": "input"}
        return None

    def execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a registered handler with a consistent result envelope.

        Domain validation remains with handlers; schemas describe LLM inputs.
        Exceptions become tool failures; process cancellation still propagates.
        """
        invalid = self.argument_error(name, arguments)
        if invalid is not None:
            return invalid
        try:
            data = self._tools[name][1](**arguments)
            return {"ok": True, "tool": name, "data": data}
        except PolicyHalt:
            raise
        except Exception as exc:
            return failure(name, exc, service=self.metadata(name).source)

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
                    raise ToolFailure(result["error"], result.get("error_category", "fatal"),
                                      details=result.get("error_details"))
                return result["data"]
            return handler

        for schema in schemas:
            self.register(schema, adapt(schema["name"]), metadata=metadata)
