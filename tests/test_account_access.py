"""Configured-account regression tests; all provider responses are synthetic."""
from pathlib import Path
import importlib.util
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/code'))
from account_access import ACCOUNT_TOOL, PLAYLIST_TOOL, account_read_intent, account_chat, get_account_info

PLAYLIST = 'Hello encore, can you view the playlists on my ListenBrainz account?'
IDENTITY = 'why dont you have the correct credentials? Whats my username?'
USER = 'fixture-account'
TOKEN = 'fixture-secret-token-12345'
PLAYLIST_URL = 'https://listenbrainz.org/playlist/11111111-1111-4111-8111-111111111111'


@pytest.mark.parametrize('prompt,tool', [(PLAYLIST,PLAYLIST_TOOL),(IDENTITY,ACCOUNT_TOOL),
    ('Show me my playlists.',PLAYLIST_TOOL),('Can you list my ListenBrainz playlists?',PLAYLIST_TOOL),
    ("What's my ListenBrainz username?",ACCOUNT_TOOL),('Verify my ListenBrainz credentials.',ACCOUNT_TOOL)])
def test_read_intent(prompt,tool):
    assert account_read_intent(prompt)==tool


@pytest.mark.parametrize('prompt', ['Delete my playlists','Show my playlists and delete the first one',
    'Show me Alice’s playlists','Show my playlists with jazz in their names',
    'What is a ListenBrainz username?', 'Build an On This Day playlist based on my ListenBrainz tastes',
    'Show my playlists and my recent listens','I prefer swing music','What is my token?'])
def test_unrelated_or_compound_requests_are_not_intercepted(prompt):
    assert account_read_intent(prompt) is None


class Auth:
    def __init__(self, result): self.result=result; self.calls=0
    def validate_listenbrainz_token(self):
        self.calls+=1
        if isinstance(self.result, Exception): raise self.result
        return self.result


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv('LISTENBRAINZ_USER',USER)
    monkeypatch.setenv('LISTENBRAINZ_TOKEN',TOKEN)
    monkeypatch.setenv('ENCORE_USER_ID','different-memory-scope')


def test_account_projection_never_exposes_token(configured):
    b=Auth({'valid':True,'user_name':USER,'token':TOKEN,'extra':'private'})
    data=get_account_info(b)
    assert b.calls==1 and data=={'configured_username':USER,'authenticated_username':USER,
                                'authentication_status':'valid','matches_configured_account':True}
    assert TOKEN not in json.dumps(data) and 'different-memory-scope' not in json.dumps(data)


def test_no_token_does_not_make_network_call(configured,monkeypatch):
    monkeypatch.delenv('LISTENBRAINZ_TOKEN')
    b=Auth(AssertionError('No call expected'))
    data=get_account_info(b)
    assert b.calls==0 and data['authentication_status']=='token_not_configured'
    assert data['configured_username']==USER and data['authenticated_username'] is None


def test_invalid_token_and_account_mismatch(configured):
    invalid=get_account_info(Auth({'valid':False,'user_name':USER}))
    assert invalid['authentication_status']=='invalid' and invalid['authenticated_username'] is None
    mismatch=get_account_info(Auth({'valid':True,'user_name':'another-account'}))
    assert mismatch['matches_configured_account'] is False
    assert 'differs' in final(ACCOUNT_TOOL,{'ok':True,'data':mismatch})['answer']


def test_malformed_or_failed_provider_response(configured):
    with pytest.raises(ValueError): get_account_info(Auth({'valid':'yes'}))
    with pytest.raises(ValueError): get_account_info(Auth({'valid':True,'user_name':TOKEN}))
    with pytest.raises(TimeoutError): get_account_info(Auth(TimeoutError('fixture')))


def function(reply): return reply['message']['tool_calls'][0]['function']


def final(tool,result):
    f=function(account_chat(tool,[{'tool':tool,'result':result}],[{'name':tool},{'name':'final_answer'}]))
    assert f['name']=='final_answer'
    return f['arguments']


@pytest.mark.parametrize('tool,args',[(ACCOUNT_TOOL,{}),(PLAYLIST_TOOL,{'limit':25})])
def test_one_read_then_finalization(tool,args):
    assert function(account_chat(tool,[],[{'name':tool}]))=={'name':tool,'arguments':args}
    f=final(tool,{'ok':False,'error_category':'transient'})
    assert f['confidence']=='low' and 'does not establish missing or invalid credentials' in f['answer']
    assert f['status']=='answered_low_confidence'


def test_empty_or_limited_playlist_listing(configured):
    f=final(PLAYLIST_TOOL,{'ok':True,'data':{'playlists':[{'playlist':{'title':'Fixture Jazz','identifier':PLAYLIST_URL}}]}})
    assert f['confidence']=='high' and 'Fixture Jazz' in f['answer'] and 'first 25' in f['answer']
    assert f['sources']==[PLAYLIST_URL]
    empty=final(PLAYLIST_TOOL,{'ok':True,'data':{'playlists':[]}})
    assert 'no playlists were returned' in empty['answer']
    assert 'examined page' in empty['answer']


def test_unavailable_tool_does_not_try_a_different_action():
    f=function(account_chat(PLAYLIST_TOOL,[],[{'name':'create_playlist'}]))
    assert f['name']=='final_answer' and f['arguments']['confidence']=='low'


def test_full_agent_exact_reproduction(tmp_path,monkeypatch,configured):
    if importlib.util.find_spec('brainz') is None:
        pytest.skip('requires full Encore checkout')
    from agent import EncoreAgent
    from music_tools import MusicTools
    from tracing import Trace
    from working_memory import CompressionConfig
    from runtime_modes import FixtureWikipedia
    from router import ToolRouter

    class Provider(Auth):
        def __init__(self): super().__init__({'valid':True,'user_name':USER}); self.reads=[]
        def _get(self, service, path, params=None):
            assert service=='ListenBrainz' and path==f'user/{USER}/playlists'
            self.reads.append(path)
            return {'playlists':[{'playlist':{'title':'Fixture Jazz','identifier':PLAYLIST_URL}}]}
        def execute_tool(self,*args): raise AssertionError('No unrelated provider calls')
    class NoModel:
        model='fixture-no-inference'
        def chat(self,*args,**kwargs): raise AssertionError('Deterministic account reads do not use inference')
        def generate(self,*args,**kwargs): raise AssertionError('No routing or validation inference for exact account reads')
    b=Provider()
    def no_approval(*args): raise AssertionError('Read must not enter approval gate')
    monkeypatch.chdir(tmp_path)
    m=MusicTools(b,memory_path=tmp_path/'memory.sqlite3',user_id=USER)
    with EncoreAgent(local=NoModel(),brainz=b,music=m,wikipedia=FixtureWikipedia(),
                     router=ToolRouter(lambda _: '{"domains":["listening"]}'),approve=no_approval,
                     working_memory=CompressionConfig(enabled=True)) as a:
        a.trace=Trace(tmp_path/'traces')
        first=a.ask(PLAYLIST,allow_cloud=False)
        second=a.ask(IDENTITY,allow_cloud=False)
        assert first.status.value==second.status.value=='answered'
        assert first.steps==second.steps==2
        assert [e['tool'] for e in first.tool_log]==[PLAYLIST_TOOL,'final_answer']
        assert [e['tool'] for e in second.tool_log]==[ACCOUNT_TOOL,'final_answer']
        assert 'Fixture Jazz' in first.answer and USER in second.answer
        assert b.calls==1 and len(b.reads)==1
        events=[json.loads(line) for line in a.trace.path.read_text().splitlines()]
        assert sum(e['event']=='account_read_config' for e in events)==2
        assert not any(e['event']=='approval' for e in events)
        assert TOKEN not in json.dumps(events)
    m.close()
