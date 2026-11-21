
"""Agent orchestration tests: offline by default, live opt-in."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "code"))

from agent import EncoreAgent  # noqa: E402


class FakeLocal:
    def __init__(self, *messages):
        self.messages = list(messages)
        self.requests = []

    def chat(self, messages, *, tools=None):
        self.requests.append((list(messages), tools))
        return {"message": self.messages.pop(0)}


class FakeBrainz:
    def __init__(self):
        self.calls = []

    def discovered_definitions(self):
        return [{
            "name": "wikipedia_summary", "description": "Fixture summary",
            "parameters": {"type": "object", "properties": {"title": {"type": "string"}},
                           "required": ["title"]},
        }]

    def execute_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return {
            "ok": True,
            "tool": name,
            "data": {
                "artists": [
                    {"name": "Django Reinhardt"}
                ]
            },
        }


class FakeCloud:
    def __init__(self):
        self.calls = []

    def generate(self, prompt, *, system=None):
        self.calls.append((prompt, system))
        return "Cloud synthesis"


@pytest.fixture(autouse=True)
def offline_wikipedia(request, monkeypatch):
    if not request.node.name.startswith("test_live_"):
        monkeypatch.setattr("agent.WikipediaTools", lambda **kwargs: FakeBrainz())
        monkeypatch.setattr(FakeBrainz, "close", lambda self: None, raising=False)


def test_tool_call_and_result_returned_to_model():
    local = FakeLocal(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "type": "function",
                    "function": {
                        "name": "musicbrainz_search_artists",
                        "arguments": {
                            "query": "Django Reinhardt",
                            "limit": 1,
                        },
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "Django Reinhardt was found.",
        },
    )

    brainz = FakeBrainz()
    agent = EncoreAgent(local=local, brainz=brainz)

    result = agent.ask("Find Django Reinhardt")

    assert result.answer == "Django Reinhardt was found."
    assert result.steps == 2
    assert len(brainz.calls) == 1

    tool_message = local.requests[1][0][-1]
    assert tool_message["role"] == "tool"
    assert "Django Reinhardt" in tool_message["content"]
    assert not result.used_openai


def test_model_can_consult_openai():
    local = FakeLocal(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "type": "function",
                    "function": {
                        "name": "consult_openai",
                        "arguments": {
                            "question": "Compare gypsy swing and bebop",
                        },
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "Here is a nuanced comparison.",
        },
    )

    cloud = FakeCloud()

    agent = EncoreAgent(
        local=local,
        cloud=cloud,
        brainz=FakeBrainz(),
    )

    result = agent.ask("Compare two jazz styles")

    assert result.used_openai
    assert result.answer == "Here is a nuanced comparison."
    assert len(cloud.calls) == 1


def test_deep_flag_forces_cloud_synthesis():
    cloud = FakeCloud()

    agent = EncoreAgent(
        local=FakeLocal({
            "role": "assistant",
            "content": "Local analysis",
        }),
        cloud=cloud,
        brainz=FakeBrainz(),
    )

    result = agent.ask(
        "Explain jazz harmony",
        deep=True,
    )

    assert result.answer == "Cloud synthesis"
    assert result.used_openai
    assert len(cloud.calls) == 1


def test_bad_tool_arguments_do_not_crash_loop():
    local = FakeLocal(
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "function": {
                        "name": "musicbrainz_search_artists",
                        "arguments": "not JSON",
                    },
                }
            ],
        },
        {
            "role": "assistant",
            "content": "Could not parse tool args",
        },
    )

    agent = EncoreAgent(
        local=local,
        brainz=FakeBrainz(),
    )

    result = agent.ask("Find something")

    assert result.tool_log[0]["result"]["ok"] is False


def test_wikipedia_tool_is_advertised_and_dispatched_through_registry():
    wikipedia = FakeBrainz()
    brainz = FakeBrainz()
    local = FakeLocal(
        {"tool_calls": [{"function": {
            "name": "wikipedia_summary", "arguments": {"title": "Jazz"},
        }}]},
        {"content": "Found context."},
    )
    with EncoreAgent(local=local, brainz=brainz, wikipedia=wikipedia) as agent:
        result = agent.ask("Explain jazz", allow_cloud=False)
        assert agent.registry.metadata("wikipedia_summary").source == "Wikipedia"
        assert agent.registry.metadata("musicbrainz_find_recordings").read_only
    assert wikipedia.calls == [("wikipedia_summary", {"title": "Jazz"})]
    assert brainz.calls == []
    assert result.tool_log[0]["result"]["ok"]
    names = {tool["function"]["name"] for tool in local.requests[0][1]}
    assert "wikipedia_summary" in names
    assert "musicbrainz_find_recordings" in names
    assert "consult_openai" not in names


@pytest.mark.skipif(
    os.getenv("RUN_AGENT_LIVE") != "1",
    reason="Set RUN_AGENT_LIVE=1 for the live API test",
)
def test_live_agent_search():
    with EncoreAgent() as agent:
        result = agent.ask(
            "Use MusicBrainz tools to find Django "
            "Reinhardt's artist MBID. Do not guess "
            "the MBID; call the search tool first.",
            allow_cloud=False,
        )

    assert result.answer
    assert any(
        item["tool"] == "musicbrainz_search_artists"
        for item in result.tool_log
    )

    print("\nLIVE:", result.answer)


@pytest.mark.skipif(
    os.getenv("RUN_OPENAI_AGENT_LIVE") != "1",
    reason="Set RUN_OPENAI_AGENT_LIVE=1 for paid API testing",
)
def test_live_openai_escalation():
    with EncoreAgent() as agent:
        result = agent.ask(
            "How does swing differ from bebop?",
            deep=True,
        )

    assert result.used_openai
    assert result.answer

    print("\nCLOUD:", result.answer)
