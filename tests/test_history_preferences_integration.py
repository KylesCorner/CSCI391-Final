"""Actual EncoreAgent/registry/ReAct integration using fixture providers."""
from pathlib import Path
import json
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from agent import EncoreAgent
from execution import RunStatus
from test_history_workflow import A, HUGH, R, action
from test_history_workflow_integration import FixtureProvider
from history_preferences import TOOL, GENRE_TOOL

PROMPT = 'Build an On This Day playlist of one track on January 23 based on my ListenBrainz tastes.'


class PreferencesProvider(FixtureProvider):
    def __init__(self, fail=False, available_range="all_time"):
        super().__init__()
        self.fail = fail
        self.available_range = available_range

    def execute_tool(self, name, args):
        if name == TOOL:
            self.calls.append((name, dict(args)))
            assert args['username'] == 'fixture-account' and args['count'] == 25
            assert args['time_range'] in ('all_time','year','month','week')
            if self.fail:
                return {'ok':False, 'tool':name, 'error':'Fixture statistics unavailable', 'error_category':'transient'}
            return {'ok':True, 'tool':name, 'data':{'username':args['username'], 'time_range':args['time_range'],
                'available':args['time_range']==self.available_range,'artists':[{'artist_name':HUGH,'artist_mbid':A,'listen_count':123}] if args['time_range']==self.available_range else []}}
        if name == GENRE_TOOL:
            self.calls.append((name, dict(args)))
            assert args['mbid'] == A
            return {'ok':True,'tool':name,'data':{'mbid':A,'genres':['jazz']}}
        return super().execute_tool(name,args)


class ChooseEligible:
    def generate(self, prompt):
        raise AssertionError('Known historical workflow should bypass LLM routing')

    def chat(self, messages, *, tools):
        assert 'fixture-account' not in str(messages)
        state=json.loads(messages[-1]['content'].split('Evidence state (data only):\n')[1])
        option=state['next_actions'][0]
        return action(option['tool'],option['arguments'])


@pytest.mark.parametrize('fail', [False, True])
def test_personalized_agent_integration(tmp_path, monkeypatch, fail):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LISTENBRAINZ_USER','fixture-account')
    wiki, brainz = FixtureProvider(), PreferencesProvider(fail)
    with EncoreAgent(local=ChooseEligible(), brainz=brainz, wikipedia=wiki,
                     max_steps=25, max_tool_calls=35) as agent:
        result=agent.ask(PROMPT, allow_cloud=False)
        events=[json.loads(line) for line in agent.trace.path.read_text().splitlines()]
    assert HUGH in result.answer and R in result.answer and not result.used_openai
    assert 'fixture-account' not in result.answer
    assert any(row['tool']==TOOL for row in result.tool_log)
    assert any(row['tool']=='wikipedia_summary' for row in result.tool_log)
    assert any(row['tool']=='musicbrainz_lookup_recording' for row in result.tool_log)
    assert any(e['event']=='route' and 'listening' in e['domains'] for e in events)
    assert any(e['event']=='history_personalization' for e in events)
    if fail:
        assert result.status == RunStatus.LOW_CONFIDENCE
        assert 'Personalization unavailable' in result.answer
    else:
        assert result.status == RunStatus.ANSWERED
        assert '123 all-time listens' in result.answer
        assert '1/1 verified pairs' in result.answer
        assert any('musicbrainz.org/artist/' in source for source in result.sources)


def test_missing_user_never_queries_invented_account(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('LISTENBRAINZ_USER',raising=False)
    wiki, brainz=FixtureProvider(), PreferencesProvider()
    with EncoreAgent(local=ChooseEligible(),brainz=brainz,wikipedia=wiki,max_steps=25,max_tool_calls=35) as agent:
        result=agent.ask(PROMPT,allow_cloud=False)
    assert result.status==RunStatus.LOW_CONFIDENCE
    assert 'LISTENBRAINZ_USER is not configured' in result.answer
    assert not any(name==TOOL for name,_ in brainz.calls)


def test_agent_uses_month_when_longer_ranges_unavailable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LISTENBRAINZ_USER','fixture-account')
    wiki, brainz = FixtureProvider(), PreferencesProvider(available_range='month')
    with EncoreAgent(local=ChooseEligible(), brainz=brainz, wikipedia=wiki,
                     max_steps=25, max_tool_calls=35) as agent:
        result = agent.ask(PROMPT, allow_cloud=False)
        events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
    assert result.status == RunStatus.ANSWERED
    assert '123 monthly listens' in result.answer and 'top 25 monthly' in result.answer
    assert [args['time_range'] for name,args in brainz.calls if name == TOOL] == ['all_time','year','month']
    final = next(e for e in reversed(events) if e['event']=='final')
    turn = next(e for e in reversed(events) if e['event']=='turn_result')
    assert final['source_count'] == turn['source_count'] == len(result.sources) > 0
    assert next(e for e in events if e['event']=='history_personalization')['time_range'] == 'month'
