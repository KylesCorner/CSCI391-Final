"""6B regressions. Model and provider calls are synthetic, not live inference."""
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from ensemble.checkpoints import Checkpoints
from ensemble.messages import (Action, CurationInput, HistoricalEvent, MatchingInput,
    MatchingMessage, RecordingMatch, Request, ResearchInput, ResearchMessage)
from ensemble.pipeline import Pipeline
from ensemble.specialists import (HistoryResearchAgent, RecordingMatcherAgent, PlaylistCuratorAgent,
    MatchingState, build_specialists, _Selector)

A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
B = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
R = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
S = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd'
EVENT = HistoricalEvent(artist='Fixture Artist', event_date=date(1930,1,23), kind='births',
                        source_url='https://en.wikipedia.org/wiki/Fixture_Artist')
NAMES = ['wikipedia_music_on_this_day', 'wikipedia_summary', 'musicbrainz_search_artists',
         'musicbrainz_get_artist_recordings', 'musicbrainz_lookup_recording', 'listenbrainz_top_artists', 'create_playlist']
SCHEMAS = [{'name': n, 'description': n, 'parameters': {'type':'object'}} for n in NAMES]

class Trace:
    def __init__(self): self.events = []
    def emit(self, event, **fields): self.events.append((event,fields))

class Model:
    def __init__(self, index=0, invalid=None): self.calls=[]; self.index=index; self.invalid=invalid
    def chat(self, messages, *, tools):
        actions = json.loads(messages[-1]['content'].split('\n',1)[1])['eligible_actions']
        self.calls.append((messages,tools,actions))
        action = self.invalid or actions[min(self.index,len(actions)-1)]
        return {'message':{'tool_calls':[{'function':{'name':action['tool'],'arguments':action['arguments']}}]}}


def req(**kwargs):
    return Request(run_id=uuid4().hex,month=1,day=23,count=1,**kwargs)


def test_selector_model_can_choose_nonfirst_eligible_action():
    model, trace = Model(index=1), Trace()
    selector = _Selector(model, SCHEMAS, trace,'research', {'wikipedia_summary'})
    result = selector.choose(req(), [('wikipedia_summary',{'title':'First'}),('wikipedia_summary',{'title':'Second'})])
    assert result.arguments == {'title':'Second'}
    assert [t['function']['name'] for t in model.calls[0][1]] == ['wikipedia_summary']
    assert trace.events[-1][1]['status'] == 'accepted'


@pytest.mark.parametrize('invalid',[
    {'tool':'create_playlist','arguments':{}},
    {'tool':'wikipedia_summary','arguments':{'title':'Invented'}},
    {'tool':'wikipedia_summary','arguments':{'title':'First','extra':True}},
])
def test_selector_invalid_actions_fall_back_without_dispatch(invalid):
    model, trace = Model(invalid=invalid), Trace()
    selector = _Selector(model,SCHEMAS,trace,'research',{'wikipedia_summary'})
    assert selector.choose(req(),[('wikipedia_summary',{'title':'First'})]).arguments == {'title':'First'}
    assert len(model.calls)==1
    assert trace.events[-1][1]['status']=='fallback'


def test_no_schema_fails_closed():
    model, trace = Model(), Trace()
    selector = _Selector(model,[],trace,'research',{'wikipedia_summary'})
    with pytest.raises(LookupError): selector.choose(req(),[('wikipedia_summary',{'title':'First'})])
    assert not model.calls


@pytest.mark.parametrize('payload',[
    {'mbid':R,'title':'Song','artist':'Other','artist_mbids':[B]},
    {'mbid':S,'title':'Song','artist':'Fixture Artist','artist_mbids':[A]},
    {'mbid':R,'title':'','artist':'Fixture Artist','artist_mbids':[A]},
])
def test_lookup_guard_rejects_wrong_identity_or_missing_metadata(payload):
    def must_not_observe(*args): pytest.fail('invalid result reached baseline verifier')
    state=MatchingState(req(),(EVENT,),SimpleNamespace(observe=must_not_observe),catalog={A:(R,)})
    agent=RecordingMatcherAgent(Model(),SCHEMAS,Trace())
    agent.observe(state,Action(tool='musicbrainz_lookup_recording',arguments={'mbid':R}),{'ok':True,'data':payload})


def test_catalog_guard_limits_to_credited_recordings():
    state=MatchingState(req(),(EVENT,),None)
    agent=RecordingMatcherAgent(Model(),SCHEMAS,Trace())
    agent.observe(state,Action(tool='musicbrainz_get_artist_recordings',arguments={'artist_mbid':A,'limit':3}),
        {'ok':True,'data':{'recordings':[{'mbid':R,'artist_mbids':[A]}, {'mbid':S,'artist_mbids':[B]}, {'mbid':R,'artist_mbids':[A]}]}})
    assert state.catalog == {A:(R,)}


class Registry:
    def __init__(self, *, ambiguous=False, wrong_date=False, wrong_credit=False, discovery_error=False):
        self.calls=[]; self.ambiguous=ambiguous; self.wrong_date=wrong_date; self.wrong_credit=wrong_credit; self.discovery_error=discovery_error
    def metadata(self,name): return SimpleNamespace(read_only=name!='create_playlist')
    def tool_definitions(self): return SCHEMAS
    def execute_tool(self,name,args):
        self.calls.append((name,args))
        if name=='wikipedia_music_on_this_day':
            if self.discovery_error: return {'ok':False,'error_category':'transient'}
            data={'month':1,'day':23,'matches':[{'year':1930,'type':'births','event':'jazz guitarist','article':{'title':'Fixture Artist'}}]}
        elif name=='wikipedia_summary':
            data={'title':'Fixture Artist','source_url':EVENT.source_url,'result':{'summary':f'Fixture Artist (January {24 if self.wrong_date else 23}, 1930 – January 1, 2000) was a jazz guitarist.'}}
        elif name=='musicbrainz_search_artists':
            data={'artists':[{'name':'Fixture Artist','mbid':A}]+([{'name':'Fixture Artist','mbid':B}] if self.ambiguous else [])}
        elif name=='musicbrainz_get_artist_recordings':
            data={'recordings':[{'mbid':R,'artist_mbids':[A]}]}
        elif name=='musicbrainz_lookup_recording':
            data={'mbid':R,'title':'Fixture Song','artist':'Fixture Artist','artist_mbids':[B if self.wrong_credit else A]}
        elif name=='listenbrainz_top_artists':
            data={'username':args['username'],'time_range':args['time_range'],'available':True,
                  'artists':[{'artist_name':'Fixture Artist','artist_mbid':A,'listen_count':10}]}
        else: pytest.fail(f'unexpected provider dispatch: {name}')
        return {'ok':True,'data':data}


def pipeline(tmp_path,registry,model=None):
    # These tests must run against actual repository evidence/adapter modules.
    pytest.importorskip('history_evidence')
    pytest.importorskip('history_preferences')
    model, trace = model or Model(), Trace()
    agents=build_specialists(model=model,registry=registry,trace=trace,username='fixture-user')
    return Pipeline(store=Checkpoints(tmp_path/'runs.sqlite3'),registry=registry,agents=agents,trace=trace), model, trace


def test_specialists_real_evidence_contract_end_to_end(tmp_path):
    registry=Registry()
    p,model,trace=pipeline(tmp_path,registry)
    result=p.start('fixture',req(genre='jazz',personalized=True),max_steps=25)
    assert result.status=='answered'
    assert result.messages['curation'].recording_mbids==(UUID(R),)
    assert result.messages['curation'].personalization=='applied'
    prompts={c[0][0]['content'] for c in model.calls}
    assert len(prompts)==2
    assert len(model.calls)==5
    assert all('fixture-user' not in json.dumps(c) for c in model.calls)
    assert any(e=='agent_step' and f['stage']=='matching' and f['phase']=='observe' for e,f in trace.events)
    assert p.resume('fixture',result.run_id).messages==result.messages
    assert len(registry.calls)==6


@pytest.mark.parametrize('flags,forbidden',[({'ambiguous':True},'musicbrainz_get_artist_recordings'),
    ({'wrong_date':True},'musicbrainz_search_artists'),({'wrong_credit':True},None)])
def test_no_unverified_recordings_cross_boundary(tmp_path,flags,forbidden):
    registry=Registry(**flags)
    p,_,_=pipeline(tmp_path,registry)
    result=p.start('fixture',req(),max_steps=25)
    assert result.status=='answered_low_confidence'
    assert not result.messages['matching'].matches
    if forbidden: assert forbidden not in [n for n,_ in registry.calls]


def test_required_discovery_failure_is_resumable(tmp_path):
    registry=Registry(discovery_error=True)
    p,_,_=pipeline(tmp_path,registry)
    result=p.start('fixture',req(),max_steps=25)
    assert result.status=='stuck' and result.error_stage=='research'
    registry.discovery_error=False
    assert p.resume('fixture',result.run_id).status=='answered'


def test_curator_never_claims_name_only_personalization():
    pytest.importorskip('history_preferences')
    r=req(personalized=True)
    msg=MatchingMessage(run_id=r.run_id,matches=(RecordingMatch(event=EVENT,artist_mbid=UUID(A),recording_mbid=UUID(R),title='Song',credit='Fixture Artist'),))
    agent=PlaylistCuratorAgent(username='fixture-user')
    state=agent.start(CurationInput(request=r,matching=msg))
    action=agent.choose(state)
    agent.observe(state,action,{'ok':True,'data':{'username':'fixture-user','time_range':'all_time','available':True,'artists':[{'artist_name':'Fixture Artist','artist_mbid':B,'listen_count':100}]}})
    assert agent.finish(state).personalization=='unavailable'
    assert agent.finish(state).recording_mbids==(UUID(R),)


def test_curator_ranks_direct_evidence_and_omits_unsupported():
    from ensemble.specialists import CurationState
    r=req(personalized=True)
    def match(a, rec):
        return RecordingMatch(event=EVENT,artist_mbid=UUID(a),recording_mbid=UUID(rec),title='Song',credit='Fixture Artist')
    state=CurationState(r,(match(A,R),match(B,S)),SimpleNamespace(score=lambda mbid: 20 if mbid==B else 0))
    msg=PlaylistCuratorAgent().finish(state)
    assert msg.personalization=='applied' and msg.recording_mbids==(UUID(S),)


def test_curator_no_personalization_preserves_order():
    from ensemble.specialists import CurationState
    r=req()
    match=RecordingMatch(event=EVENT,artist_mbid=UUID(A),recording_mbid=UUID(R),title='Song',credit='Fixture Artist')
    state=CurationState(r,(match,),None)
    agent=PlaylistCuratorAgent()
    assert agent.choose(state) is None
    assert agent.finish(state).personalization=='not_requested'
    assert agent.finish(state).recording_mbids==(UUID(R),)
