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
    def __init__(self, fail=False):
        super().__init__()
        self.fail = fail

    def execute_tool(self, name, args):
        if name == TOOL:
            self.calls.append((name, dict(args)))
            assert args == {'username':'fixture-account', 'count':25, 'time_range':'all_time'}
            if self.fail:
                return {'ok':False, 'tool':name, 'error':'Fixture statistics unavailable', 'error_category':'transient'}
            return {'ok':True, 'tool':name, 'data':{'username':args['username'], 'time_range':'all_time',
                'available':True,'artists':[{'artist_name':HUGH,'artist_mbid':A,'listen_count':123}]}}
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
