"""Repository-level acceptance tests for planning and validator composition."""
import json
import pytest
from test_history_composites_integration import Provider, ChooseEligible
from test_plan_executor import markdown
import agent as agent_module
from agent import EncoreAgent
from execution import RunStatus
from validator import VALIDATOR_PROMPT


class PlannedLocal(ChooseEligible):
    def __init__(self, personalized):
        super().__init__()
        self.personalized = personalized
        self.generations = 0  # Planner calls only.
        self.validator_generations = 0
        self.contexts = []

    def generate(self, prompt, *, system=None):
        if system == VALIDATOR_PROMPT:
            self.validator_generations += 1
            return json.dumps({
                'verdict': 'pass',
                'rules': [],
                'reason': 'Fixture answer matches the verified historical evidence.',
            })
        assert system is not None and 'Execution contract' in system
        self.generations += 1
        return markdown(self.personalized)

    def chat(self, messages, *, tools):
        self.contexts.append(messages)
        assert any('Current plan' in m['content'] for m in messages)
        return super().chat(messages, tools=tools)


@pytest.mark.parametrize('index', [0, 1, 2])
@pytest.mark.parametrize('validator_enabled', [False, True],
                         ids=['planning-only', 'planning-with-validator'])
def test_three_goldens_with_planning(tmp_path, monkeypatch, index, validator_enabled):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LISTENBRAINZ_USER', 'fixture-account')
    provider = Provider(index)
    monkeypatch.setattr(agent_module, 'requested_day', lambda prompt: (provider.month, provider.day))
    local = PlannedLocal(index == 2)
    with EncoreAgent(local=local, brainz=provider, wikipedia=provider,
                     history_composites=True, planning=True, validator=validator_enabled,
                     max_steps=25, max_tool_calls=35) as agent:
        result = agent.ask(provider.prompt, allow_cloud=False)
        events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
    assert result.status == RunStatus.ANSWERED
    assert all(name in result.answer for name in provider.names)
    assert local.generations == 1 and local.contexts
    assert sum(e['event'] == 'plan' for e in events) == 1
    final = next(e for e in events if e['event'] == 'plan_complete')
    assert final['complete'] and all('[x]' in line for line in final['markdown_lines'])
    assert any(e['event'] == 'plan_step_attempt' for e in events)
    assert not result.used_openai
    assert len(provider.calls) <= 34

    # Fail-open must not masquerade as a successful combined integration test.
    assert not any(e['event'] == 'validator_error' for e in events)
    outcomes = [e for e in events if e['event'] == 'validator_outcome']
    decisions = [e for e in events if e['event'] == 'validator_decision']
    assert len(outcomes) == 1
    assert outcomes[0]['revisions'] == 0
    if validator_enabled:
        assert local.validator_generations == 1
        assert outcomes[0]['outcome'] == 'pass'
        assert len(decisions) == 1
        assert decisions[0]['attempt'] == 0
        assert decisions[0]['verdict'] == 'pass'
        assert decisions[0]['origin'] == 'model'
        assert decisions[0]['hard_violations'] == []
    else:
        assert local.validator_generations == 0
        assert outcomes[0]['outcome'] == 'disabled'
        assert not decisions


def test_planner_failure_stops_before_history_reads(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    provider = Provider(0)

    class Bad(PlannedLocal):
        def generate(self, prompt, *, system=None):
            assert system is not None and 'Execution contract' in system
            self.generations += 1
            return 'invalid'

    local = Bad(False)
    with EncoreAgent(local=local, brainz=provider, wikipedia=provider,
                     history_composites=True, planning=True, validator=True,
                     max_steps=25, max_tool_calls=35) as agent:
        result = agent.ask(provider.prompt, allow_cloud=False)
        events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
    assert result.status == RunStatus.LOW_CONFIDENCE and not provider.calls
    assert local.generations == 2 and result.steps == 0
    assert local.validator_generations == 0
    assert not any(e['event'] == 'validator_decision' for e in events)
