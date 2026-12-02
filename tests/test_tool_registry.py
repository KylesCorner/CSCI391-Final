"""Offline coverage for registration, result contracts, and group adapters."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "code"))

from tool_registry import ToolMetadata, ToolRegistry


def schema(name="echo"):
    return {
        "name": name, "description": "Echo text",
        "parameters": {
            "type": "object", "properties": {"text": {"type": "string"}},
            "required": ["text"], "additionalProperties": False,
        },
    }


def test_registration_metadata_and_schema_isolation():
    registry = ToolRegistry()
    definition = schema()
    metadata = ToolMetadata(source="test", cost="free", read_only=False)
    registry.register(definition, lambda text: text, metadata=metadata)
    definition["parameters"]["required"].clear()
    exported = registry.tool_definitions()
    assert exported[0]["parameters"]["required"] == ["text"]
    exported[0]["name"] = "changed"
    assert registry.tool_definitions()[0]["name"] == "echo"
    assert registry.metadata("echo") == metadata
    assert "source" not in registry.tool_definitions()[0]
    assert registry.execute_tool("echo", {"text": "hello"}) == {
        "ok": True, "tool": "echo", "data": "hello",
    }


def test_duplicate_registration_preserves_original_handler():
    registry = ToolRegistry()
    metadata = ToolMetadata(source="test")
    registry.register(schema(), lambda **args: "original", metadata=metadata)
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register(schema(), lambda **args: "replacement", metadata=metadata)
    assert registry.execute_tool("echo", {"text": "hello"})["data"] == "original"


def test_dispatch_errors_and_recovery():
    registry = ToolRegistry()

    def handler(text):
        if text == "fail":
            raise ValueError("Invalid text")
        return text

    registry.register(schema(), handler, metadata=ToolMetadata(source="test"))
    assert registry.execute_tool("missing", {}) == {
        "ok": False, "tool": "missing", "error": "Unknown tool", "error_category": "input",
    }
    assert registry.execute_tool("echo", []) == {
        "ok": False, "tool": "echo", "error": "Tool arguments must be an object", "error_category": "input",
    }
    assert registry.execute_tool("echo", {"text": "fail"}) == {
        "ok": False, "tool": "echo", "error": "Invalid text", "error_category": "input",
    }
    assert not registry.execute_tool("echo", {})["ok"]
    assert registry.execute_tool("echo", {"text": "recovered"})["ok"]


@pytest.mark.parametrize("ok", [True, False])
def test_group_adapter_preserves_result_without_double_wrapping(ok):
    registry = ToolRegistry()
    expected = ({"ok": True, "tool": "echo", "data": {"value": 3}} if ok else
                {"ok": False, "tool": "echo", "error": "API unavailable", "error_category": "fatal"})

    def dispatch(name, arguments):
        assert name == "echo"
        assert arguments == {"text": "hello"}
        return expected

    registry.register_group([schema()], dispatch, metadata=ToolMetadata(source="test"))
    assert registry.execute_tool("echo", {"text": "hello"}) == expected


def test_duplicate_group_does_not_partially_register():
    registry = ToolRegistry()
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register_group(
            [schema(), schema()], lambda name, args: {},
            metadata=ToolMetadata(source="test"),
        )
    assert registry.tool_definitions() == []
