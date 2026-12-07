"""Offline reproductions of failure *classes* in the December 7 live traces.

Biographies and structured rows are synthetic, not captured provider payloads.
"""
from datetime import date
from pathlib import Path
import ast
import sys
from uuid import UUID
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/code'))
from brainz import BrainzTools, tool_definitions
from history_evidence import HistoryEvidence, render_history
from history_resolution import resolve_artist, structured_event, band_links
from history_workflow import HistoryWorkflow, TOOLS
from history_composites import HistoryComposites, expand_history_log
from history_diagnostics import history_report
from execution import AgentResult, RunStatus


def mid(n):
    return str(UUID(int=n, version=4))

PERSON, RIVAL, GROUP = mid(1), mid(2), mid(3)
TITLE = 'Example Musician'
DATE = date(2000, 12, 7)
URL = 'https://en.wikipedia.org/wiki/Example_Musician'


def person(mid=PERSON, name=TITLE, **changes):
    return {'mbid': mid, 'name': name, 'type': 'Person',
            'life_span': {'begin':'1940-01-01', 'end': DATE.isoformat(), 'ended':True}, **changes}


def ok(name, data):
    return {'ok':True, 'tool':name, 'data':data}


def fixture_ev(prompt='Which musicians died on this day?', text='Example Musician (unparsed lifespan) was a guitarist.', description='English guitarist', url=URL):
    ev = HistoryEvidence(12,7)
    flow = HistoryWorkflow(ev, prompt)
    ev.observe('wikipedia_music_on_this_day', {}, ok('wikipedia_music_on_this_day', {'month':12,'day':7,'matches':[
        {'year':2000,'type':'deaths','article':{'title':TITLE,'url':url,'description':description}}]}))
    ev.observe('wikipedia_summary', {'title':TITLE}, ok('wikipedia_summary', {'title':TITLE,'source_url':url,'result':{'title':TITLE,'summary':text}}))
    flow.attempted.add(('wikipedia_summary', TITLE.casefold()))
    flow.discovery_attempted = True
    return ev, flow


def observe_search(ev, rows):
    return ev.observe('musicbrainz_search_artists', {'query':TITLE,'limit':5}, ok('musicbrainz_search_artists', {'artists':rows}))


def test_missing_prose_date_recovers_from_full_structured_person_date():
    ev, flow = fixture_ev()
    assert not ev.verified
    assert flow._options() == [('musicbrainz_search_artists', {'query':TITLE,'limit':5})]
    observe_search(ev, [person()])
    assert ev.event_rows()[0]['date_source'] == f'https://musicbrainz.org/artist/{PERSON}'
    assert ev.event_rows()[0]['date'] == '2000-12-07'
    result = render_history(AgentResult(answer='',steps=3,status=RunStatus.ANSWERED,confidence='medium'),ev,flow.prompt)
    assert 'Structured lifespan:' in result.answer
    assert f'https://musicbrainz.org/artist/{PERSON}' in result.sources


@pytest.mark.parametrize('kind,wanted,span', [('births',date(1986,12,7),{'begin':'1986-12-07','end':None,'ended':False}),
                                               ('deaths',DATE,{'begin':'1940-01-01','end':'2000-12-07','ended':True})])
def test_birth_and_death_types(kind,wanted,span):
    row=person(life_span=span)
    assert structured_event(row,TITLE,wanted,kind,[], 'American guitarist') == (True,True,False)


@pytest.mark.parametrize('changes', [
    {'type':'Group'}, {'life_span':{'end':'2000'}}, {'life_span':{'end':'2000-12'}},
    {'life_span':{'end':'2000-12-08'}}, {'life_span':{'end':'2000-12-07','ended':False}},
    {'life_span':{'begin':'2001-01-01','end':'2000-12-07','ended':True}},
])
def test_partial_conflicting_and_nonperson_dates_not_certified(changes):
    ev,_=fixture_ev()
    observe_search(ev,[person(**changes)])
    assert not ev.event_rows()
    assert not ev.artist_ids


@pytest.mark.parametrize('text', [
    'Example Musician (January 1, 1940 – December 8, 2000) was a guitarist.',
    'Example Musician died on December 8, 2000.',
    'Example Musician (January 2, 1940 – December 7, 2000) was a guitarist.',
])
def test_recognized_biography_contradiction_blocks_artist(text):
    ev,_=fixture_ev(text=text)
    observe_search(ev,[person()])
    assert not ev.artist_ids
    assert not any(row.get('date_source') for row in ev.verified.values())


def test_same_name_disambiguation_by_full_date():
    ev,_=fixture_ev()
    rival=person(RIVAL,life_span={'begin':'1950-01-01','end':'2000-12-08','ended':True})
    result=observe_search(ev,[rival,person()])
    assert ev.artist_ids[TITLE.casefold()]==PERSON
    assert result['data']['history_artist_identity']['status']=='structured_lifespan_match'


def test_two_positive_identity_matches_abstain():
    ev,_=fixture_ev()
    observe_search(ev,[person(RIVAL),person()])
    assert not ev.artist_ids and not ev.event_rows()


@pytest.mark.parametrize('alias_type,expected',[('Legal name',True),('Artist name',True),('Search hint',False),(None,False)])
def test_alias_requires_official_type_and_full_date(alias_type,expected):
    ev,_=fixture_ev(text='Different Legal Name (unparsed lifespan) was a guitarist.')
    observe_search(ev,[person(name='Different Legal Name',aliases=[{'name':TITLE,'type':alias_type}])])
    assert bool(ev.event_rows()) is expected


def test_person_type_and_date_do_not_certify_musician():
    ev,_=fixture_ev(text='Example Musician (unparsed lifespan) was an actor.',description='Actor')
    observe_search(ev,[person()])
    assert ev.verified and not ev.event_rows()


def test_wrong_source_identity_blocks_recovery():
    ev,_=fixture_ev(url='https://en.wikipedia.org/wiki/Unrelated_Person')
    observe_search(ev,[person()])
    assert not ev.verified and not ev.artist_ids


def test_search_adapter_preserves_structured_metadata(monkeypatch):
    brainz=object.__new__(BrainzTools)
    monkeypatch.setattr(brainz,'_get',lambda *_a,**_k:{'artists':[{'id':PERSON,'name':TITLE,'type':'Person','life-span':{'end':DATE.isoformat()}, 'aliases':[{'name':'Stage Name','type':'Artist name'}]}]})
    row=brainz.musicbrainz_search_artists(TITLE)['artists'][0]
    assert row['life_span']['end']==DATE.isoformat()
    assert row['aliases']==[{'name':'Stage Name','type':'Artist name'}]
    schema=next(x for x in tool_definitions() if x['name']=='musicbrainz_get_artist_recordings')
    assert schema['parameters']['properties']['associated_bands']['type']=='boolean'


def membership(direction='forward',kind='member of band',parent=PERSON):
    return {'artist_mbid':parent,'relationships':[{'artist_mbid':GROUP,'artist_name':'Fixture Band','relationship_type':kind,'direction':direction}]}


@pytest.mark.parametrize('direction,kind,parent,expected', [('forward','member of band',PERSON,True),('backward','member of band',PERSON,False),('forward','collaboration',PERSON,False),('forward','member of band',RIVAL,False)])
def test_relationship_direction_and_identity(direction,kind,parent,expected):
    assert bool(band_links(membership(direction,kind,parent),PERSON)) is expected


@pytest.mark.parametrize('credit,accepted', [(GROUP,True),(RIVAL,False)])
def test_band_fallback_full_workflow(credit,accepted):
    ev,flow=fixture_ev('Build a 2-track On This Day playlist.')
    observe_search(ev,[person()])
    flow.attempted.add(('musicbrainz_search_artists', TITLE.casefold()))
    direct={'artist_mbid':PERSON,'limit':3}
    empty=ok('musicbrainz_get_artist_recordings',{'artist_mbid':PERSON,'recordings':[]})
    flow.observe('musicbrainz_get_artist_recordings',direct,ev.observe('musicbrainz_get_artist_recordings',direct,empty))
    assert flow._options()[0][1]['associated_bands'] is True
    calls=[]
    def execute(name,args,*,expected_artist=None):
        assert flow._allowed(name,args,flow._options())
        calls.append(name)
        if name=='musicbrainz_get_artist_recordings':
            assert args['associated_bands'] is True
            data={'artist_mbid':PERSON,'band_membership':membership(),'queried_band_mbids':[GROUP],
                  'recordings':[{'mbid':mid(10+i),'title':f'Song {i}','artist':'Fixture Band','artist_mbids':[GROUP]} for i in range(2)]}
        elif name=='musicbrainz_lookup_recording':
            data={'mbid':args['mbid'],'title':'Fixture recording','artist':'Fixture Band','artist_mbids':[credit]}
        else:
            raise AssertionError(name)
        raw=ok(name,data)
        if expected_artist:
            raw['history_expected_artist']=expected_artist
        return flow.observe(name,args,ev.observe(name,args,raw))
    comp=HistoryComposites(flow,max_steps=8,max_tool_calls=10)
    log=[]
    for _ in range(8):
        fn=comp.chat(lambda *_a,**_k:{},[],[{'name':n} for n in TOOLS|{'final_answer'}])['message']['tool_calls'][0]['function']
        if fn['name']=='final_answer':
            final=fn['arguments']; break
        result=comp.execute(fn['name'],fn['arguments'],execute)
        log.append({'tool':fn['name'],'arguments':fn['arguments'],'result':result})
    else: raise AssertionError('did not terminate')
    assert comp.primitive_calls==len(calls)==len(list(expand_history_log(log)))
    assert bool(ev.selected_rows()) is accepted
    if accepted:
        assert len(ev.selected_rows())==2
        assert 'individual performance not verified' in final['answer']
    else:
        assert final['status']=='answered_low_confidence'


def test_reserve_candidates_are_not_verified_automatically():
    ev=HistoryEvidence(12,7)
    ev.observe('wikipedia_music_on_this_day',{},ok('wikipedia_music_on_this_day',{'month':12,'day':7,'matches':[],
        'reserve_candidates':[{'type':'deaths','year':2000,'article':{'title':TITLE,'url':URL,'description':'Guitarist'}}]}))
    assert len(ev.candidates)==1 and not ev.verified


@pytest.mark.parametrize('module',['history_dates','history_resolution','history_evidence','history_workflow','history_diagnostics','brainz','wikipedia_tools'])
def test_no_regex_imports(module):
    tree=ast.parse((ROOT/'src/code'/f'{module}.py').read_text())
    for node in ast.walk(tree):
        if isinstance(node,ast.Import):
            assert all(x.name.split('.')[0] not in {'re','regex'} for x in node.names)
        elif isinstance(node,ast.ImportFrom):
            assert (node.module or '').split('.')[0] not in {'re','regex'}


@pytest.mark.parametrize('title,kind,year,description', [
    ('Nita Strauss','births',1986,'American guitarist'),
    ('Greg Lake','deaths',2016,'English musician'),
    ('Junaid Jamshed','deaths',2016,'Pakistani singer'),
    ('Chick Willis','deaths',2013,'American blues singer'),
    ('Kari Tapio','deaths',2010,'Finnish singer'),
])
def test_december_7_failure_class_fixture(title,kind,year,description):
    # The log establishes candidate names, date and rejected prose; the
    # structured rows and opaque summary below are constructed test inputs.
    ev=HistoryEvidence(12,7)
    prompt='Which musicians were born or died on this day?'
    flow=HistoryWorkflow(ev,prompt)
    url='https://en.wikipedia.org/wiki/'+title.replace(' ','_')
    ev.observe('wikipedia_music_on_this_day',{},ok('wikipedia_music_on_this_day',{'month':12,'day':7,'matches':[
        {'type':kind,'year':year,'article':{'title':title,'url':url,'description':description}}]}))
    ev.observe('wikipedia_summary',{'title':title},ok('wikipedia_summary',{'title':title,'source_url':url,'result':{'title':title,'summary':title+' — biography date format unavailable.'}}))
    assert not ev.event_rows()
    flow.discovery_attempted=True
    flow.attempted.add(('wikipedia_summary',title.casefold()))
    assert flow._options()[0][0]=='musicbrainz_search_artists'
    row={'mbid':PERSON,'type':'Person','name':title,'life_span':{'begin' if kind=='births' else 'end':f'{year}-12-07'}}
    ev.observe('musicbrainz_search_artists',{'query':title,'limit':5},ok('musicbrainz_search_artists',{'artists':[row]}))
    assert ev.event_rows()[0]['kind']==kind
    assert ev.event_rows()[0]['date']==f'{year}-12-07'


def test_band_adapter_reads_only_documented_groups(monkeypatch):
    brainz=object.__new__(BrainzTools)
    calls=[]
    def get(service,path,params):
        calls.append((path,params))
        if path==f'artist/{PERSON}':
            assert params['inc']=='artist-rels'
            return {'id':PERSON,'name':TITLE,'relations':[
                {'target-type':'artist','type':'collaboration','direction':'forward','artist':{'id':RIVAL,'name':'Unrelated'}},
                {'target-type':'artist','type':'member of band','direction':'forward','artist':{'id':GROUP,'name':'Fixture Band'}}]}
        assert path=='recording' and params['query']==f'arid:{GROUP}'
        return {'count':2,'recordings':[
            {'id':mid(11),'title':'Other','artist-credit':[{'name':'Other','artist':{'id':RIVAL,'name':'Other'}}]},
            {'id':mid(12),'title':'Band track','artist-credit':[{'name':'Fixture Band','artist':{'id':GROUP,'name':'Fixture Band'}}]}]}
    monkeypatch.setattr(brainz,'_get',get)
    data=brainz.musicbrainz_get_artist_recordings(PERSON,limit=2,associated_bands=True)
    assert data['queried_band_mbids']==[GROUP]
    assert [row['mbid'] for row in data['recordings']]==[mid(12)]
    assert len(calls)==2
    assert data['band_membership']['artist_mbid']==PERSON


def test_diagnostics_reports_structured_recovery():
    ev,flow=fixture_ev()
    log=[{'tool':'wikipedia_music_on_this_day','arguments':{},'result':ok('wikipedia_music_on_this_day',{'month':12,'day':7,'matches':[{'type':'deaths','year':2000,'article':{'title':TITLE,'url':URL,'description':'English guitarist'}}]})},
         {'tool':'wikipedia_summary','arguments':{'title':TITLE},'result':ok('wikipedia_summary',{'title':TITLE,'source_url':URL,'result':{'title':TITLE,'summary':'Example Musician (unparsed lifespan) was a guitarist.'}})},
         {'tool':'musicbrainz_search_artists','arguments':{'query':TITLE,'limit':5},'result':ok('musicbrainz_search_artists',{'artists':[person()]})}]
    report=history_report(12,7,log,prompt=flow.prompt)
    assert 'Date source: structured MusicBrainz person lifespan' in report
    assert 'Identity resolution: structured_lifespan_match' in report
    assert 'Musician role: PASS' in report
