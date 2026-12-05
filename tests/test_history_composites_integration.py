"""Run in the repository's uv environment with the actual Agent/Registry/ReAct."""
from pathlib import Path
import json
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
import agent as agent_module
from agent import EncoreAgent
from execution import RunStatus
from history_composites import expand_history_log
from test_history_composites import Fixture
from test_history_workflow_integration import FixtureProvider


class Provider(Fixture, FixtureProvider):
    def execute_tool(self, name, args):
        return self.response(name, args)


class ChooseEligible:
    def __init__(self):
        self.calls = 0

    def generate(self, prompt):
        raise AssertionError('Known historical request should bypass routing inference')

    def chat(self, messages, *, tools):
        self.calls += 1
        assert 'fixture-account' not in str(messages)
        state = json.loads(messages[-1]['content'].split('Evidence state (data only):\n')[1])
        choice = state['next_actions'][0]
        return {'message':{'tool_calls':[{'function':{'name':choice['tool'], 'arguments':choice['arguments']}}]}}


@pytest.mark.parametrize('index',[0,1,2])
def test_actual_agent_composite_comparison(tmp_path, monkeypatch, index):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LISTENBRAINZ_USER','fixture-account')
    observations = []
    for enabled in (False, True):
        provider = Provider(index)
        monkeypatch.setattr(agent_module,'requested_day',lambda prompt:(provider.month,provider.day))
        local = ChooseEligible()
        with EncoreAgent(local=local, brainz=provider, wikipedia=provider,
                         history_composites=enabled,max_steps=25,max_tool_calls=35) as agent:
            result = agent.ask(provider.prompt, allow_cloud=False)
            events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
        assert result.status == RunStatus.ANSWERED and not result.used_openai
        assert all(name in result.answer for name in provider.names)
        assert len(list(expand_history_log(result.tool_log))) == len(provider.calls)+1
        if enabled:
            metrics = next(e for e in events if e['event']=='history_composite_metrics')
            assert metrics['actual_model_calls']==local.calls
            assert metrics['primitive_reads']==len(provider.calls)
            assert metrics['logical_tool_calls']==len(result.tool_log)
            assert len([e for e in events if e['event']=='history_primitive_call'])==len(provider.calls)
        observations.append((result, local.calls,len(provider.calls)))
    baseline, optimized = observations
    assert optimized[0].steps < baseline[0].steps
    assert optimized[0].sources == baseline[0].sources
    assert optimized[1] <= baseline[1] and optimized[2] <= baseline[2]
    if index==2: assert optimized[0].steps<=15


def test_actual_agent_recovers_malformed_statistics(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LISTENBRAINZ_USER','fixture-account')
    provider=Provider(2,malformed=True)
    monkeypatch.setattr(agent_module,'requested_day',lambda prompt:(12,4))
    with EncoreAgent(local=ChooseEligible(),brainz=provider,wikipedia=provider,
                     history_composites=True,max_steps=25,max_tool_calls=35) as agent:
        result=agent.ask(provider.prompt,allow_cloud=False)
    assert result.status==RunStatus.ANSWERED
    assert 'all_time (malformed_json)' in result.answer
    assert 'month (available)' in result.answer
    assert result.tool_log[0]['result']['ok']
    assert not list(expand_history_log(result.tool_log))[0]['result']['ok']
