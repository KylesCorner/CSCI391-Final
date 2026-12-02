"""Opt-in semantic evaluation of the actual Ollama router, not mocked JSON.

RUN_ROUTER_LIVE=1 uv run python -m pytest -q -s tests/test_router_live.py
Only public fixture prompts go to Ollama; no music API, MCP or cloud calls.
"""
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/code"))
from llm import LLM
from router import Domain, ToolRouter


@pytest.mark.parametrize("prompt,expected", [
    ("Show my five most recent listens", {Domain.LISTENING}),
    ("Which tracks have I played lately?", {Domain.LISTENING}),
    ("Show my ListenBrainz listening history", {Domain.LISTENING}),
    ("Show my loved and hated recordings", {Domain.LISTENING}),
    ("Explain the origins of swing music", {Domain.HISTORY}),
    ("What happened in music on November 21?", {Domain.HISTORY}),
    ("Find five recordings by Benny Goodman", {Domain.CATALOG}),
    ("Show my recent plays and give historical context about their artists", {Domain.LISTENING, Domain.HISTORY}),
])
def test_live_router_semantics(prompt, expected):
    if os.getenv("RUN_ROUTER_LIVE") != "1":
        pytest.skip("Set RUN_ROUTER_LIVE=1 to evaluate the actual Ollama router")
    client = LLM("ollama")
    try:
        result = ToolRouter(classifier=client.generate).route(prompt)
    finally:
        client.close()
    actual = set(result.domains)
    print(f"{prompt!r}: domains={sorted(actual)}, fallback={result.fallback}, reason={result.reason}")
    assert not result.fallback, f"Router failed: {result.reason}"
    assert actual == expected
