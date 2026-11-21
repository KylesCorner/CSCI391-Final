
"""Wikipedia MCP smoke tests: offline and opt-in live integration."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.types import CallToolResult, TextContent

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "src" / "code"))

from wikipedia_tools import (  # noqa: E402
    WikipediaTools,
    tool_definitions,
    _decode,
)


# --------------------------------------------------
# Offline tests
# --------------------------------------------------

def test_tool_definitions():
    tools = tool_definitions()

    # Only the local date helper has a static schema. MCP schemas are discovered.
    assert len(tools) == 1
    assert tools[0]["name"] == "wikipedia_music_on_this_day"

    assert all(
        tool["parameters"]["type"] == "object"
        for tool in tools
    )

    json.dumps(tools)


def test_unknown_tool():
    with WikipediaTools() as wiki:
        result = wiki.execute_tool(
            "not_registered",
            {},
        )

    assert result["ok"] is False


def test_search_dispatch_offline(monkeypatch):
    async def fake_mcp(self, tool, args):
        assert tool == "search_wikipedia"
        assert args == {
            "query": "Django Reinhardt",
            "limit": 2,
        }

        return {
            "results": [
                {"title": "Django Reinhardt"}
            ]
        }

    monkeypatch.setattr(
        WikipediaTools,
        "_mcp",
        fake_mcp,
    )

    with WikipediaTools() as wiki:
        result = wiki.execute_tool(
            "wikipedia_search",
            {
                "query": "Django Reinhardt",
                "limit": 2,
            },
        )

    assert result["ok"]
    assert (
        result["data"]["result"]["results"][0]["title"]
        == "Django Reinhardt"
    )


def test_on_this_day_music_filter_offline(monkeypatch):
    sample = {
        "events": [
            {
                "year": 1952,
                "text": "A jazz concert opened in the city.",
                "pages": [{
                    "title": "Jazz",
                    "description": "Music genre",
                    "extract": "Jazz is a music genre.",
                    "content_urls": {
                        "desktop": {
                            "page": "https://en.wikipedia.org/wiki/Jazz"
                        }
                    },
                }],
            },
            {
                "year": 1944,
                "text": "A bridge opened in the city.",
                "pages": [{
                    "title": "Bridge",
                    "description": "Road infrastructure",
                }],
            },
        ],
        "births": [{
            "year": 1900,
            "text": "Example Person was born.",
            "pages": [{
                "title": "Example_person",
                "description": "Jazz pianist",
                "content_urls": {
                    "desktop": {
                        "page": "https://en.wikipedia.org/wiki/Example_person"
                    }
                },
            }],
        }],
        "deaths": [],
        "selected": [],
    }

    response = Mock()
    response.json.return_value = sample
    response.raise_for_status.return_value = None

    with WikipediaTools() as wiki:
        monkeypatch.setattr(
            wiki._http,
            "get",
            lambda url: response,
        )

        result = wiki.execute_tool(
            "wikipedia_music_on_this_day",
            {
                "month": 11,
                "day": 21,
                "limit": 5,
            },
        )

    assert result["ok"], result
    assert result["data"]["returned"] == 2

    assert all(
        "bridge" not in event["event"].lower()
        for event in result["data"]["matches"]
    )

    assert result["data"]["matches"][0]["year"] == 1952


def test_invalid_date_offline():
    with WikipediaTools() as wiki:
        result = wiki.execute_tool(
            "wikipedia_music_on_this_day",
            {
                "month": 2,
                "day": 30,
            },
        )

    assert result["ok"] is False


# --------------------------------------------------
# Decoder tests
# --------------------------------------------------


def test_decode_structured_content():
    """Test decoding when structured content is present."""
    result = CallToolResult(
        content=[],
        structured_content={"key": "value"},
        is_error=False,
    )
    
    from wikipedia_tools import _decode
    decoded = _decode(result)
    assert decoded == {"key": "value"}


def test_decode_text_content_json():
    """Test decoding when text content contains JSON."""
    result = CallToolResult(
        content=[
            TextContent(type="text", text='{"key": "value"}')
        ],
        structured_content=None,
        is_error=False,
    )
    
    from wikipedia_tools import _decode
    decoded = _decode(result)
    assert decoded == {"key": "value"}


def test_decode_text_content_plain():
    """Test decoding when text content contains plain text."""
    result = CallToolResult(
        content=[
            TextContent(type="text", text="plain text")
        ],
        structured_content=None,
        is_error=False,
    )
    
    from wikipedia_tools import _decode
    decoded = _decode(result)
    assert decoded == "plain text"


def test_decode_text_content_multiple():
    """Test decoding when multiple text blocks are present."""
    result = CallToolResult(
        content=[
            TextContent(type="text", text="first"),
            TextContent(type="text", text="second")
        ],
        structured_content=None,
        is_error=False,
    )
    
    from wikipedia_tools import _decode
    decoded = _decode(result)
    assert decoded == ["first", "second"]


def test_decode_mcp_error():
    """Test decoding when MCP reports an error."""
    result = CallToolResult(
        content=[TextContent(type="text", text="error occurred")],
        structured_content=None,
        is_error=True,
    )
    
    from wikipedia_tools import _decode
    try:
        _decode(result)
        assert False, "Should have raised RuntimeError"
    except RuntimeError as e:
        assert "Wikipedia MCP error" in str(e)


def test_decode_error_in_json():
    """Test decoding when JSON contains an error field."""
    result = CallToolResult(
        content=[
            TextContent(type="text", text='{"error": "something went wrong"}')
        ],
        structured_content=None,
        is_error=False,
    )
    
    from wikipedia_tools import _decode
    try:
        _decode(result)
        assert False, "Should have raised RuntimeError"
    except RuntimeError as e:
        assert "Wikipedia MCP error" in str(e)


# --------------------------------------------------
# Live tests
# --------------------------------------------------


@pytest.mark.skipif(
    os.getenv("RUN_WIKIPEDIA_LIVE") != "1",
    reason="Set RUN_WIKIPEDIA_LIVE=1",
)
def test_live_mcp_connection():
    with WikipediaTools() as wiki:
        names = wiki.list_server_tools()
    
    print("\nAvailable MCP tools:", names)

    assert {
        "search_wikipedia",
        "get_summary",
        "extract_key_facts",
        "get_sections",
    } <= set(names)
    assert len(names) == 4


@pytest.mark.skipif(
    os.getenv("RUN_WIKIPEDIA_LIVE") != "1",
    reason="Set RUN_WIKIPEDIA_LIVE=1",
)
def test_live_wikipedia_search_and_summary():
    with WikipediaTools() as wiki:
        search = wiki.execute_tool(
            "wikipedia_search",
            {
                "query": "Django Reinhardt",
                "limit": 2,
            },
        )

        summary = wiki.execute_tool(
            "wikipedia_summary",
            {"title": "Django Reinhardt"},
        )

    print("\nSearch:", str(search)[:500])
    print("\nSummary:", str(summary)[:500])

    assert search["ok"], search
    assert summary["ok"], summary
    assert summary["data"]["result"]


@pytest.mark.skipif(
    os.getenv("RUN_WIKIPEDIA_LIVE") != "1",
    reason="Set RUN_WIKIPEDIA_LIVE=1",
)
def test_live_facts_sections_and_missing_article():
    with WikipediaTools() as wiki:
        facts = wiki.execute_tool("wikipedia_facts", {"title": "Django Reinhardt", "count": 2})
        sections = wiki.execute_tool("wikipedia_sections", {"title": "Django Reinhardt"})
        missing = wiki.execute_tool("wikipedia_summary", {
            "title": "Encore nonexistent test article 8e2e74e0d4494aa08e6caa011c649ae4"
        })
    assert facts["ok"], facts
    assert sections["ok"], sections
    assert facts["data"]["result"]["facts"]
    assert sections["data"]["result"]["sections"]
    assert not missing["ok"], missing
    assert missing["error_category"] == "input"


@pytest.mark.skipif(
    os.getenv("RUN_WIKIPEDIA_LIVE") != "1",
    reason="Set RUN_WIKIPEDIA_LIVE=1",
)
def test_live_music_on_this_day():
    with WikipediaTools() as wiki:
        result = wiki.execute_tool(
            "wikipedia_music_on_this_day",
            {
                "month": 11,
                "day": 21,
                "limit": 3,
            },
        )

    print(
        "\nOn This Day:",
        json.dumps(result, indent=2)[:2000],
    )

    assert result["ok"], result
    assert result["data"]["month"] == 11
    assert result["data"]["day"] == 21
    assert result["data"]["returned"] <= 3


# --------------------------------------------------
# Live tests
# --------------------------------------------------

@pytest.mark.skipif(
    os.getenv("RUN_WIKIPEDIA_LIVE") != "1",
    reason="Set RUN_WIKIPEDIA_LIVE=1",
)
def test_live_mcp_connection():
    with WikipediaTools() as wiki:
        names = wiki.list_server_tools()

    print("\nAvailable MCP tools:", names)

    assert {
        "search_wikipedia",
        "get_summary",
        "extract_key_facts",
        "get_sections",
    } <= set(names)


@pytest.mark.skipif(
    os.getenv("RUN_WIKIPEDIA_LIVE") != "1",
    reason="Set RUN_WIKIPEDIA_LIVE=1",
)
def test_live_wikipedia_search_and_summary():
    with WikipediaTools() as wiki:
        search = wiki.execute_tool(
            "wikipedia_search",
            {
                "query": "Django Reinhardt",
                "limit": 2,
            },
        )

        summary = wiki.execute_tool(
            "wikipedia_summary",
            {"title": "Django Reinhardt"},
        )

    print("\nSearch:", str(search)[:500])
    print("\nSummary:", str(summary)[:500])

    assert search["ok"], search
    assert summary["ok"], summary
    assert summary["data"]["result"]


@pytest.mark.skipif(
    os.getenv("RUN_WIKIPEDIA_LIVE") != "1",
    reason="Set RUN_WIKIPEDIA_LIVE=1",
)
def test_live_music_on_this_day():
    with WikipediaTools() as wiki:
        result = wiki.execute_tool(
            "wikipedia_music_on_this_day",
            {
                "month": 11,
                "day": 21,
                "limit": 3,
            },
        )

    print(
        "\nOn This Day:",
        json.dumps(result, indent=2)[:2000],
    )

    assert result["ok"], result
    assert result["data"]["month"] == 11
    assert result["data"]["day"] == 21
    assert result["data"]["returned"] <= 3
