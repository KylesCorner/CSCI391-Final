"""Scoped Wikipedia MCP boundary: runtime schemas, deadlines, retries and traces."""
from contextlib import asynccontextmanager
from copy import deepcopy
import asyncio
import json
import time
from typing import Any

import anyio
from jsonschema import Draft202012Validator, ValidationError
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from mcp.types import PaginatedRequestParams
from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT, INVALID_PARAMS
from mcp.shared.exceptions import MCPError

from tool_result import ToolFailure
from tracing import Trace, sanitized_arguments

# Stable public aliases, NOT copies of server input schemas.
ALLOWLIST = {
    "search_wikipedia": ("wikipedia_search", "Do not use this when verifying recording identities or MBIDs."),
    "get_summary": ("wikipedia_summary", "Do not use this when a MusicBrainz catalog match is required."),
    "extract_key_facts": ("wikipedia_facts", "Do not use this when facts require independent date or recording verification."),
    "get_sections": ("wikipedia_sections", "Do not use this when searching for an unknown article title."),
}


def classify(exc: Exception) -> ToolFailure:
    if isinstance(exc, BaseExceptionGroup):
        leaves = [classify(child) for child in exc.exceptions if isinstance(child, Exception)]
        return next((child for child in leaves if child.category != "transient"),
                    leaves[0] if leaves else ToolFailure("MCP operation failed"))
    if isinstance(exc, ToolFailure):
        return exc
    if isinstance(exc, MCPError):
        if exc.code in {CONNECTION_CLOSED, REQUEST_TIMEOUT}:
            return ToolFailure("MCP connection closed or timed out", "transient")
        if exc.code == INVALID_PARAMS:
            return ToolFailure("MCP rejected input parameters", "input")
    if isinstance(exc, (TimeoutError, ConnectionError, EOFError, OSError,
                        anyio.EndOfStream, anyio.BrokenResourceError)):
        return ToolFailure("MCP connection failed or timed out", "transient")
    # Never echo arbitrary server exception strings (they can include credentials).
    return ToolFailure("MCP protocol or response failure", "fatal")


def decode(result: Any) -> Any:
    if result.is_error:
        text = " ".join(block.text for block in result.content if getattr(block, "type", None) == "text")
        # Only trust our pinned launcher's explicit machine category, not prose.
        for category in ("input", "transient", "fatal"):
            if f"ENCORE_{category.upper()}:" in text:
                raise ToolFailure(f"Wikipedia MCP {category} failure", category)
        raise ToolFailure("Wikipedia MCP error: server rejected call", "fatal")
    data = result.structured_content
    if data is None:
        texts = [block.text for block in result.content if getattr(block, "type", None) == "text"]
        if not texts:
            raise ToolFailure("Wikipedia MCP returned no content", "fatal")
        if len(texts) == 1:
            try:
                data = json.loads(texts[0])
            except json.JSONDecodeError:
                data = texts[0]
        else:
            data = texts
    if isinstance(data, dict) and (data.get("error") or data.get("status") in {"error", "failed"}):
        raise ToolFailure("Wikipedia MCP error: application failure", "fatal")
    return data


class WikipediaMCP:
    def __init__(self, server_params, *, timeout=30.0, trace=None, session_factory=None):
        if timeout <= 0:
            raise ValueError("MCP timeout must be positive")
        self.server_params = server_params
        self.timeout = timeout
        self.trace = trace if trace is not None else Trace()
        self.session_factory = session_factory or self._session
        self.schemas: dict[str, dict[str, Any]] = {}
        self.server = {"server": "Wikipedia", "server_version": None, "protocol_version": None}

    @asynccontextmanager
    async def _session(self):
        # Suppress third-party stderr: it can contain raw queries and error bodies.
        import os
        with open(os.devnull, "w") as errors:
            async with stdio_client(self.server_params(), errlog=errors) as (read, write):
                async with ClientSession(read, write) as session:
                    yield session

    async def _request(self, session, event, operation, *, tool=None, arguments=None, attempt=1):
        started = time.monotonic()
        fields = {"tool": tool, "arguments": sanitized_arguments(arguments or {}), "attempt": attempt}
        try:
            # Cancels the SDK request on expiry. Transport teardown terminates the
            # per-operation subprocess too; sync upstream workers cannot keep it alive.
            with anyio.fail_after(self.timeout):
                result = await operation()
            if event == "mcp_init":
                self.server = {"server": result.server_info.name,
                               "server_version": result.server_info.version,
                               "protocol_version": result.protocol_version}
            if event == "mcp_call":
                result = decode(result)
        except Exception as exc:
            error = classify(exc)
            self.trace.emit(event, **self.server, **fields, status="error",
                            error_category=error.category, elapsed_ms=round((time.monotonic()-started)*1000, 3))
            raise error from None
        self.trace.emit(event, **self.server, **fields, status="ok", error_category=None,
                        elapsed_ms=round((time.monotonic()-started)*1000, 3))
        return result

    async def _prepare(self, session):
        await self._request(session, "mcp_init", session.initialize)
        tools = []
        cursor = None
        seen_cursors = set()
        while True:
            page = await self._request(session, "mcp_list", lambda: session.list_tools(
                params=PaginatedRequestParams(cursor=cursor) if cursor else None))
            tools.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                break
            if len(tools) > 200 or cursor in seen_cursors:
                raise ToolFailure("Unbounded MCP discovery", "fatal")
            seen_cursors.add(cursor)
        discovered = {}
        for tool in tools:
            if tool.name not in ALLOWLIST:
                continue
            if tool.name in discovered:
                raise ToolFailure("Duplicate MCP tool", "fatal")
            # Pinned source review establishes read-only behavior. Also reject drift.
            if tool.annotations is None or tool.annotations.read_only_hint is not True:
                raise ToolFailure("MCP tool is not marked read-only", "fatal")
            Draft202012Validator.check_schema(tool.input_schema)
            discovered[tool.name] = {"name": ALLOWLIST[tool.name][0],
                "description": (tool.description or "") + " " + ALLOWLIST[tool.name][1],
                "parameters": deepcopy(tool.input_schema)}
        if set(discovered) != set(ALLOWLIST):
            raise ToolFailure("Required allowlisted MCP tools are missing", "fatal")
        self.schemas = discovered

    async def discover(self):
        try:
            async with self.session_factory() as session:
                await self._prepare(session)
        except Exception as exc:
            error = classify(exc)
            self.trace.emit("mcp_discovery_error", **self.server, status="error",
                            error_category=error.category)
            raise error from None
        return list(deepcopy(self.schemas).values())

    async def call(self, name, arguments):
        if name not in ALLOWLIST:
            self.trace.emit("mcp_call", **self.server, tool="[not allowlisted]",
                            arguments={}, status="error", error_category="input", elapsed_ms=0)
            raise ToolFailure("MCP tool is not allowlisted", "input")
        for attempt in (1, 2):
            try:
                async with self.session_factory() as session:
                    # Always initialize -> list -> call, including fresh retry processes.
                    await self._prepare(session)
                    try:
                        Draft202012Validator(self.schemas[name]["parameters"]).validate(arguments)
                    except ValidationError:
                        self.trace.emit("mcp_call", **self.server, tool=name,
                            arguments=sanitized_arguments(arguments), status="error",
                            error_category="input", elapsed_ms=0, attempt=attempt)
                        raise ToolFailure("Arguments do not match discovered MCP schema", "input") from None
                    return await self._request(session, "mcp_call",
                        lambda: session.call_tool(name, arguments=arguments),
                        tool=name, arguments=arguments, attempt=attempt)
            except Exception as exc:
                error = classify(exc)
                if error.category != "transient" or attempt == 2:
                    raise error from None
                await asyncio.sleep(0.25)
