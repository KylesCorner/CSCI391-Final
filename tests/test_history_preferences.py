"""Offline tests of preference evidence and the bounded historical policy."""
from pathlib import Path
import sys
import json
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from history_preferences import HistoryPreferences, TOOL, GENRE_TOOL, requested_personalization
from history_evidence import HistoryEvidence
from history_workflow import HistoryWorkflow, TOOLS
from history_diagnostics import history_report

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
C = '33333333-3333-4333-8333-333333333333'
D = '44444444-4444-4444-8444-444444444444'
R = '55555555-5555-4555-8555-555555555555'
S = '66666666-6666-4666-8666-666666666666'
PROMPT = 'Build an On This Day playlist of two tracks based on my ListenBrainz tastes on January 23.'


def ok(tool, data):
    return {'ok': True, 'tool': tool, 'data': data}


def stats(prefs, rows, **changes):
    return ok(TOOL, {'username': prefs.username, 'time_range': 'all_time', 'available': True, 'artists': rows, **changes})


def row(mbid, name='Direct Musician', count=30):
    return {'artist_mbid': mbid, 'artist_name': name, 'listen_count': count}


def genres(prefs, mbid, *labels):
    prefs.observe_genres({'mbid': mbid}, ok(GENRE_TOOL, {'mbid': mbid, 'genres': list(labels)}))


def test_direct_and_indirect_rank():
    p = HistoryPreferences('fixture')
    p.observe(p.arguments(), stats(p, [row(A, count=30), row(B, 'Other', 200)]))
    genres(p, A, 'jazz', 'swing')
    genres(p, B, 'jazz')
    genres(p, C, 'jazz', 'swing')
    assert p.match(A) == (2, 30, (), 0)
    assert p.match(C) == (1, 230, ('jazz', 'swing'), 2)
    assert p.match(A)[:2] > p.match(C)[:2]
    assert p.match(D)[0] == 0


def test_dedup_invalid_rows_and_names_not_proof():
    p = HistoryPreferences('fixture')
    p.observe(p.arguments(), stats(p, [row(A, count=2), row(A, count=30), row(A, count=5),
        {'artist_mbids': [B], 'artist_name': 'Mapped', 'listen_count': 3},
        {'artist_mbids': [C, D], 'artist_name': 'Ambiguous', 'listen_count': 90}, row(C, count=True), row('bad')]))
    assert p.counts == {A: 30, B: 3}
    assert p.hint('Direct Musician') == 30 and p.match(D)[0] == 0


@pytest.mark.parametrize('changes,expected', [({'username':'other'}, 'invalid_response'), ({'time_range':'year'}, 'invalid_response'), ({'available':False}, 'empty_history'), ({'artists':[]}, 'empty_history'), ({'artists':[row('bad')]}, 'no_mapped_artists')])
def test_unusable_preference_response(changes, expected):
    p = HistoryPreferences('fixture')
    p.observe(p.arguments(), stats(p, [row(A)], **changes))
    assert p.status == expected and not p.counts


def test_missing_configuration_and_provider_failure(monkeypatch):
    monkeypatch.delenv('LISTENBRAINZ_USER', raising=False)
    assert HistoryPreferences().status == 'missing_configuration'
    p = HistoryPreferences('fixture')
    p.observe(p.arguments(), {'ok':False})
    assert p.status == 'provider_error'


def test_no_unverified_genre_or_free_text_tag_match():
    p = HistoryPreferences('fixture')
    p.observe(p.arguments(), stats(p, [row(A)]))
    genres(p, A, 'jazz')
    p.observe_genres({'mbid':B}, ok(GENRE_TOOL, {'mbid':C, 'genres':['jazz']}))
    p.observe_genres({'mbid':B}, ok(GENRE_TOOL, {'mbid':B, 'tags':['jazz']}))
    assert p.match(B)[0] == 0


def run_policy(*, username='private-fixture', fail=False, mismatch=False):
    p = HistoryPreferences(username)
    ev = HistoryEvidence(1, 23, preferences=p)
    flow = HistoryWorkflow(ev, PROMPT)
    schemas = [{'name':n} for n in TOOLS | {TOOL, GENRE_TOOL, 'final_answer'}]
    log = []
    def model(messages, *, tools):
        assert 'private-fixture' not in str(messages)
        state = json.loads(messages[-1]['content'].split('Evidence state (data only):\n')[1])
        choice = state['next_actions'][0]
        return {'message':{'tool_calls':[{'function':{'name':choice['tool'], 'arguments':choice['arguments']}}]}}
    for _ in range(25):
        function = flow.chat(model, [], schemas)['message']['tool_calls'][0]['function']
        name, args = function['name'], function['arguments']
        if name == 'final_answer':
            return ev, flow, log, args
        assert flow._allowed(name, args, flow._options())
        args = flow.effective(name, args)
        if name == TOOL:
            assert args == {'username':username, 'count':25, 'time_range':'all_time'}
            assert not flow._allowed(name, {**args, 'username':'invented'}, flow._options())
            result = {'ok':False,'tool':name,'error':'fixture'} if fail else stats(p,[row(A),row(B,'Profile Musician',100)])
        elif name == 'wikipedia_music_on_this_day':
            result = ok(name,{'month':1,'day':23,'matches':[
                {'type':'deaths','year':2000,'article':{'title':'Genre Musician'}},
                {'type':'deaths','year':2000,'article':{'title':'Direct Musician'}}]})
        elif name == 'wikipedia_summary':
            title = args['title']
            result = ok(name,{'title':title,'source_url':'https://en.wikipedia.org/wiki/'+title.replace(' ','_'), 'result':{'title':title,'summary':title+' (January 1, 1900 – January 23, 2000) was a guitarist.'}})
        elif name == 'musicbrainz_search_artists':
            title = args['query']
            mid = (D if mismatch else A) if title=='Direct Musician' else C
            result = ok(name,{'artists':[{'mbid':mid,'name':title}]})
        elif name == GENRE_TOOL:
            result = ok(name,{'mbid':args['mbid'],'genres':['jazz'] if args['mbid'] in {B,C} else (['folk'] if args['mbid']==D else ['blues'])})
        elif name == 'musicbrainz_get_artist_recordings':
            mid = args['artist_mbid']; title = 'Direct Musician' if mid in {A,D} else 'Genre Musician'
            result = ok(name,{'recordings':[{'mbid':R if mid in {A,D} else S,'title':'Fixture song','artist':title,'artist_mbids':[mid]}]})
        elif name == 'musicbrainz_lookup_recording':
            mid = (D if mismatch else A) if args['mbid']==R else C
            result = ok(name,{'mbid':args['mbid'],'title':'Fixture song','artist':'Direct Musician' if mid in {A,D} else 'Genre Musician','artist_mbids':[mid]})
        else:
            raise AssertionError(name)
        result = flow.observe(name,args,ev.observe(name,args,result))
        log.append({'tool':name,'arguments':args,'result':result})
    raise AssertionError('fixture exceeded budget')


def test_three_provider_policy_and_ranked_output():
    ev, flow, log, final = run_policy()
    assert final['status']=='answered' and not flow.recovery
    assert log[0]['tool']==TOOL
    assert [e['artist'] for e,_ in ev.matched()]==['Direct Musician','Genre Musician']
    assert ev.preference_match('Direct Musician')[0]==2
    assert ev.preference_match('Genre Musician')[0]==1
    assert next(x for x in log if x['tool']=='wikipedia_summary')['arguments']['title']=='Direct Musician'
    report=history_report(1,23,log,personalized=True)
    assert 'direct MBID' in report and 'shared genre' in report and 'private-fixture' not in report


@pytest.mark.parametrize('kwargs', [{'username':''}, {'fail':True}, {'mismatch':True}])
def test_safe_fallback(kwargs):
    ev, flow, log, final=run_policy(**kwargs)
    assert len(ev.matched())==2
    assert ev.preference_match('Direct Musician')[0]==0
    if not kwargs.get('mismatch'):
        assert ev.preference_match('Genre Musician')[0]==0
        assert not any(x['tool']==GENRE_TOOL for x in log)
    else:
        assert final['status']=='answered_low_confidence'
    if kwargs.get('username')=='':
        assert not any(x['tool']==TOOL for x in log)


def test_request_detection():
    assert requested_personalization(PROMPT)
    assert not requested_personalization('What happened in music history on January 23?')
