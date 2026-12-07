"""Post-merge compatibility tests; provider/model fixtures, never live writes."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4
import sys
import pytest
from pydantic import ValidationError
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/code'))
from ensemble.messages import (BiographyCandidate, HistoricalEvent, RecordingMatch,
    ResearchMessage, MatchingMessage, CurationMessage, TasteEvidence, Request)
from ensemble.pipeline import RejectedMessage
from ensemble.specialists import CurationState, PlaylistCuratorAgent
from ensemble.supervisor import account_binding, normalize_request
from test_ensemble_pipeline import make
from test_ensemble_specialists import Registry, Model, Trace, SCHEMAS, A, B, R, S, EVENT
from ensemble.checkpoints import Checkpoints
from ensemble.pipeline import Pipeline
from ensemble.specialists import build_specialists


def request(**kw):
    return Request(run_id=uuid4().hex, month=1, day=23, **kw)


def record(event=EVENT, artist=A, recording=R, **kw):
    return RecordingMatch(event=event, artist_mbid=UUID(artist), recording_mbid=UUID(recording),
        title='Fixture song', credit=event.artist, **kw)


def test_expanded_wire_round_trip_and_old_resume_binding():
    req = request(count=25, playlist=True, kinds=('births',), personalized=True)
    assert Request.model_validate_json(req.model_dump_json()) == req
    assert account_binding(req, {'LISTENBRAINZ_USER':'fixture'}).startswith('account-v2:')
    assert account_binding(request(count=1), {}) == 'public-v2'
    with pytest.raises(ValidationError): request(count=26, playlist=True)


def test_candidate_requires_bound_article_and_complete_extract():
    with pytest.raises(ValidationError):
        BiographyCandidate(event=EVENT.model_copy(update={'source_url':'https://en.wikipedia.org/wiki/Other'}), texts=('x',))
    with pytest.raises(ValidationError):
        BiographyCandidate(event=EVENT, texts=('x',), feed_extract='not consulted')


def test_boundary_rejects_unverified_candidate_and_wrong_kind(tmp_path):
    p = make(tmp_path/'runs.db'); req = request(count=1, kinds=('births',))
    c = BiographyCandidate(event=EVENT, texts=('Fixture Artist was a jazz musician.',))
    research = ResearchMessage(run_id=req.run_id, events=(), candidates=(c,))
    p._validate(req, 'research', research, {}, direction='send')
    match = MatchingMessage(run_id=req.run_id, matches=(record(),))
    with pytest.raises(RejectedMessage): p._validate(req,'matching',match,{'research':research},direction='send')
    certified = MatchingMessage(run_id=req.run_id, matches=(record(structured_date=True),))
    assert p._validate(req,'matching',certified,{'research':research},direction='send') == certified
    wrong = ResearchMessage(run_id=req.run_id, events=(EVENT.model_copy(update={'kind':'deaths'}),))
    with pytest.raises(RejectedMessage): p._validate(req,'research',wrong,{},direction='send')


def test_band_association_and_multiple_tracks_are_playlist_only(tmp_path):
    p = make(tmp_path/'runs.db'); req=request(count=2)
    research = ResearchMessage(run_id=req.run_id, events=(EVENT,))
    for rows in ((record(band_mbid=UUID(B), band_name='Fixture Band'),), (record(),record(recording=S))):
        msg = MatchingMessage(run_id=req.run_id,matches=rows)
        with pytest.raises(RejectedMessage): p._validate(req,'matching',msg,{'research':research},direction='send')
        assert p._validate(req.model_copy(update={'playlist':True}),'matching',msg,{'research':research},direction='send')==msg


def test_curator_ranks_direct_before_indirect_and_labels_fallback():
    req = request(count=3, personalized=True, playlist=True)
    C = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee'
    T = 'ffffffff-ffff-4fff-8fff-ffffffffffff'
    prefs = SimpleNamespace(match=lambda mid: {A:(2,1,(),0),B:(1,100,('jazz',),2),C:(0,0,(),0)}[mid])
    rows=(record(artist=C,recording=T), record(artist=B,recording=S), record())
    result=PlaylistCuratorAgent().finish(CurationState(req,rows,prefs))
    assert result.recording_mbids == tuple(map(UUID,(R,S,T)))
    assert result.personalization == 'partial'
    assert [(t.kind,t.genres,t.supporters) for t in result.taste] == [('direct',(),0),('genre',('jazz',),2)]
    with pytest.raises(ValidationError): TasteEvidence(recording_mbid=UUID(R),kind='genre')


def test_request_scope_against_current_parser():
    pytest.importorskip('history_evidence'); pytest.importorskip('history_request'); pytest.importorskip('history_preferences')
    normal=normalize_request('Build an On This Day playlist for January 23. Do not save it.')
    assert normal.playlist and normal.count == 10
    large=normalize_request('Build a 25-track On This Day playlist for January 23 featuring musicians born on this day. Do not save it.')
    assert large.playlist and large.count == 25 and large.kinds == ('births',)
    assert normalize_request('Which musicians died on January 23?') is None
    assert normalize_request('Create an On This Day playlist for January 23.') is None
    assert normalize_request('Build an On This Day playlist for January 23 featuring Duke Ellington.') is None
    assert normalize_request('Find music history events on January 23 without jazz recordings.') is None


class ExpandedRegistry(Registry):
    def __init__(self, *, conflict=False, band=False):
        super().__init__(); self.conflict=conflict; self.band=band
    def execute_tool(self,name,args):
        self.calls.append((name,args))
        if name=='wikipedia_music_on_this_day':
            data={'month':1,'day':23,'matches':[{'year':1930,'type':'births','event':'jazz guitarist',
                'article':{'title':'Fixture Artist','url':EVENT.source_url,'description':'American jazz guitarist'}}]}
        elif name=='wikipedia_summary':
            data={'title':'Fixture Artist','source_url':EVENT.source_url,'result':{'summary':
                'Fixture Artist (January 24, 1930 – January 1, 2000) was a jazz guitarist.' if self.conflict else 'Fixture Artist was an American jazz guitarist.'}}
        elif name=='musicbrainz_search_artists':
            data={'artists':[{'name':'Legal Name','mbid':A,'type':'Person', 'aliases':[{'name':'Fixture Artist','type':'Artist name'}],
                'life_span':{'begin':'1930-01-23','end':'2000-01-01','ended':True}}]}
        elif name=='musicbrainz_get_artist_recordings':
            if self.band and args.get('associated_bands'):
                data={'artist_mbid':A,'recordings':[{'mbid':R,'artist_mbids':[B]},{'mbid':S,'artist_mbids':[B]}],
                    'queried_band_mbids':[B],'band_membership':{'artist_mbid':A,'relationships':[{'artist_mbid':B,
                    'artist_name':'Fixture Band','relationship_type':'member of band','direction':'forward'}]}}
            elif self.band: data={'artist_mbid':A,'recordings':[]}
            else: data={'artist_mbid':A,'recordings':[{'mbid':R,'artist_mbids':[A]},{'mbid':S,'artist_mbids':[A]}]}
        elif name=='musicbrainz_lookup_recording':
            data={'mbid':args['mbid'],'title':'Fixture Song','artist':'Fixture Band' if self.band else 'Legal Name','artist_mbids':[B if self.band else A]}
        else: pytest.fail(f'unexpected dispatch {name}')
        return {'ok':True,'data':data}


def run_real(tmp_path,reg,req):
    pytest.importorskip('history_evidence'); pytest.importorskip('history_resolution')
    trace=Trace(); agents=build_specialists(model=Model(),registry=reg,trace=trace)
    pipeline=Pipeline(store=Checkpoints(tmp_path/'runs.db'),registry=reg,agents=agents,trace=trace)
    return pipeline.start('fixture',req,max_steps=35,max_tool_calls=35),pipeline


@pytest.mark.parametrize('band',[False,True])
def test_alias_structured_recovery_and_two_tracks_across_handoff(tmp_path,band):
    reg=ExpandedRegistry(band=band); req=request(count=2,genre='jazz',playlist=True)
    out,p=run_real(tmp_path,reg,req)
    assert out.status=='answered'
    assert not out.messages['research'].events and out.messages['research'].candidates
    rows=out.messages['matching'].matches
    assert {m.recording_mbid for m in rows}=={UUID(R),UUID(S)} and all(m.structured_date for m in rows)
    assert all(m.band_mbid==(UUID(B) if band else None) for m in rows)
    count=len(reg.calls)
    assert p.resume('fixture',req.run_id).messages==out.messages and len(reg.calls)==count


def test_conflicting_biography_cannot_be_rescued_by_catalog(tmp_path):
    reg=ExpandedRegistry(conflict=True)
    out,_=run_real(tmp_path,reg,request(count=1,genre='jazz'))
    assert out.status=='answered_low_confidence' and not out.messages['matching'].matches
    assert not any(n=='musicbrainz_search_artists' for n,_ in reg.calls)


def test_matcher_handoff_restores_dates_and_source_texts(monkeypatch):
    from types import ModuleType
    from ensemble.messages import MatchingInput
    from ensemble.specialists import RecordingMatcherAgent
    class Evidence:
        def __init__(self,month,day,genre=None):
            self.candidates={}; self.biographies={}; self.feed_extracts={}; self.feed_descriptions={}
            self.verified={}; self.genre_evidence=set()
    module=ModuleType('history_evidence'); module.HistoryEvidence=Evidence
    module.normalize=lambda s:' '.join(s.replace('_',' ').casefold().split())
    monkeypatch.setitem(sys.modules,'history_evidence',module)
    req=request(count=2,playlist=True,kinds=('births',),genre='jazz')
    texts=('Fixture Artist was an American jazz guitarist.',)
    c=BiographyCandidate(event=EVENT,texts=texts,feed_extract=texts[0],description='Jazz guitarist')
    research=ResearchMessage(run_id=req.run_id,events=(),candidates=(c,))
    state=RecordingMatcherAgent(Model(),SCHEMAS,Trace()).start(MatchingInput(request=req,research=research))
    ev=state.evidence; key='fixture artist'
    assert ev.candidates=={(key,1930,'births'):'Fixture Artist'}
    assert ev.biographies[key]==(EVENT.source_url,list(texts))
    assert ev.feed_extracts[key]==texts[0] and ev.feed_descriptions[key]=='Jazz guitarist'
    assert not ev.verified and not ev.genre_evidence
    assert ev.playlist and ev.kinds=={'births'} and ev.target==2


def test_band_lookup_credit_still_requires_catalog_discovery():
    from ensemble.messages import Action
    from ensemble.specialists import MatchingState, RecordingMatcherAgent
    observations=[]
    evidence=SimpleNamespace(recording_association=lambda parent,row: ('band',(B,'Fixture Band'))
        if parent==A and B in row['artist_mbids'] and row['mbid']==R else None,
        observe=lambda *args: observations.append(args))
    req=request(count=2,playlist=True)
    state=MatchingState(req,(EVENT,),evidence,catalog={A:(R,)})
    matcher=RecordingMatcherAgent(Model(),SCHEMAS,Trace())
    for mbid,credits in ((S,[B]),(R,[A.replace('a','e')]),(R,[B])):
        matcher.observe(state,Action(tool='musicbrainz_lookup_recording',arguments={'mbid':mbid}),
            {'ok':True,'data':{'mbid':mbid,'artist_mbids':credits,'title':'Song','artist':'Fixture Band'}})
    assert len(observations)==1 and observations[0][2]['data']['artist_mbids']==[B]
