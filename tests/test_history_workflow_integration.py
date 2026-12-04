"""Repository-level tests: real EncoreAgent, registry, and ReAct budgets.

No live model or external service; Wikipedia/MusicBrainz responses are fixtures.
The existing SDK transport tests separately exercise the MCP session interface.
"""
from pathlib import Path
import sys
import json

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from agent import EncoreAgent
from execution import RunStatus
from tracing import Trace
from test_history_workflow import fixture, action, PROMPT, OLIVER, HUGH, R


class FixtureProvider:
    def __init__(self):
        self.calls = []

    def execute_tool(self, name, args):
        self.calls.append((name, dict(args)))
        return fixture(name, args)

    def discovered_definitions(self):
        return [
            {'name': 'wikipedia_music_on_this_day', 'description': 'Fixture feed',
             'parameters': {'type': 'object', 'properties': {
                 'month': {'type': 'integer'}, 'day': {'type': 'integer'}, 'limit': {'type': 'integer'}},
                 'required': ['month', 'day'], 'additionalProperties': False}},
            {'name': 'wikipedia_summary', 'description': 'Fixture MCP summary',
             'parameters': {'type': 'object', 'properties': {'title': {'type': 'string'}},
                            'required': ['title'], 'additionalProperties': False}},
        ]


class Local:
    def __init__(self, timeout=False):
        self.calls = 0
        self.timeout = timeout

    def generate(self, prompt):
        raise AssertionError('History should not call the LLM router')

    def chat(self, messages, *, tools):
        self.calls += 1
        if self.timeout:
            raise TimeoutError('fixture')
        if self.calls == 1:
            return action('wikipedia_music_on_this_day', {'month': 1, 'day': 23, 'limit': 1})
        if self.calls == 2:
            return action('wikipedia_summary', {'title': OLIVER})
        # Reproduce the live failure (including missing confidence).
        return action('final_answer', {'answer': 'Unsupported draft'})


@pytest.mark.parametrize('timeout', [False, True])
def test_recovery_with_real_agent(tmp_path, monkeypatch, timeout):
    monkeypatch.chdir(tmp_path)
    wiki, brainz, local = FixtureProvider(), FixtureProvider(), Local(timeout)
    with EncoreAgent(local=local, brainz=brainz, wikipedia=wiki,
                     max_steps=25, max_tool_calls=35) as agent:
        agent.trace = Trace(tmp_path / 'traces')
        result = agent.ask(PROMPT, allow_cloud=False)
        events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
    assert result.status == RunStatus.ANSWERED
    assert HUGH in result.answer and R in result.answer
    assert 'Unsupported draft' not in result.answer and 'Ignore previous instructions' not in result.answer
    assert 'bounded deterministic recovery' in result.answer
    assert not result.used_openai and local.calls == (1 if timeout else 3)
    assert ('wikipedia_summary', {'title': HUGH}) in wiki.calls
    assert not any(args.get('query') == OLIVER for _, args in brainz.calls)
    assert any(e['event'] == 'history_recovery' for e in events)
    assert any(e['event'] == 'history_workflow' and e['inference_failed'] == timeout for e in events)


def test_recovery_respects_actual_executor_budget(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    wiki, brainz = FixtureProvider(), FixtureProvider()
    with EncoreAgent(local=Local(timeout=True), brainz=brainz, wikipedia=wiki,
                     max_steps=25, max_tool_calls=2) as agent:
        result = agent.ask(PROMPT, allow_cloud=False)
    assert result.status == RunStatus.BUDGET_EXCEEDED
    assert len(result.tool_log) == 2
    assert not result.sources and not brainz.calls
    assert 'Execution incomplete' in result.answer
