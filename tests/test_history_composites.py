"""Deterministic controller comparison; no live services or inference.

The original small-fixture comparison explicitly requests three *events* so
it continues to test the historical one-recording-per-event contract. The
new default ten-track playlist contract is tested in test_historical_expansion.
"""
from pathlib import Path
import json
import sys
from uuid import UUID
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from history_composites import HistoryComposites, expand_history_log
from history_evidence import HistoryEvidence, requested_genre, normalize
from history_workflow import HistoryWorkflow, TOOLS
from history_preferences import HistoryPreferences, TOOL, GENRE_TOOL
from history_diagnostics import history_report

GOLDENS = [
    ('What happened in music history on November 21? Give me two sourced events and related verified recordings.', 11, 21, ('David Cassidy', 'Joseph Silverstein'), (2017, 2015)),
    ('Find music-history events on January 23 involving jazz musicians and connect one to a MusicBrainz recording.', 1, 23, ('Hugh Masekela',), (2018,)),
    ('On This Day, give me three sourced events and related recordings based on my ListenBrainz tastes. Omit any event without a reliable date or recording match.', 12, 4, ('Liam Clancy', 'Frank Zappa', 'Hubert Sumlin'), (2009, 1993, 2011)),
]


def mid(number):
    return str(UUID(int=number, version=4))


def ok(name, data):
    return {'ok':True, 'tool':name, 'data':data}


class Fixture:
    def __init__(self, index, *, wrong_credit=False, ambiguous=False, malformed=False, transient=False, genre_fail=False):
        self.prompt, self.month, self.day, self.names, self.years = GOLDENS[index]
        self.index = index
        self.calls = []
        self.wrong_credit = wrong_credit
        self.ambiguous = ambiguous
        self.malformed = malformed
        self.transient = transient
        self.genre_fail = genre_fail
        self.ids = {name:mid(10+i) for i,name in enumerate(self.names)}
        self.recordings = {mid(100+i*3+j):(name,j) for i,name in enumerate(self.names) for j in range(3)}
        self.profile_ids = [mid(1),mid(2),mid(3)]
        self.genre_labels = {name: ['folk','rock','blues'][i] for i,name in enumerate(self.names)}

    def response(self, name, args):
        self.calls.append((name,dict(args)))
        if name == TOOL:
            assert args['username']=='fixture-account'
            period = args['time_range']
            if self.malformed and period=='all_time':
                return {'ok':False,'tool':name,'error':'Invalid JSON','error_category':'fatal','error_details':{'service':'ListenBrainz','operation':'read','exception_type':'JSONDecodeError'}}
            return ok(name,{'username':args['username'],'time_range':period,'available':period=='month','artists':[
                {'artist_mbid':mbid,'artist_name':f'Profile {i}','listen_count':30-i*10} for i,mbid in enumerate(self.profile_ids)] if period=='month' else []})
        if name=='wikipedia_music_on_this_day':
            assert (args['month'],args['day'])==(self.month,self.day)
            return ok(name,{'month':self.month,'day':self.day,'matches':[
                {'type':'deaths','year':year,'article':{'title':title,'summary':'jazz musician' if self.index==1 else self.genre_labels[title]}} for title,year in zip(self.names,self.years)]})
        if name=='wikipedia_summary':
            import calendar
            title=args['title']; year=self.years[self.names.index(title)]
            text=f'{title} (January 1, 1900 – {calendar.month_name[self.month]} {self.day}, {year}) was a jazz musician.'
            return ok(name,{'title':title,'source_url':'https://en.wikipedia.org/wiki/'+title.replace(' ','_'),'result':{'title':title,'summary':text}})
        if name=='musicbrainz_search_artists':
            title=args['query']; assert args['limit']==5
            rows=[{'name':title,'mbid':self.ids[title]}]
            if self.ambiguous: rows.append({'name':title,'mbid':mid(99)})
            if self.transient and title==self.names[-1]:
                return {'ok':False,'tool':name,'error':'HTTP 503','error_category':'transient'}
            return ok(name,{'artists':rows})
        if name==GENRE_TOOL:
            mbid=args['mbid']
            if self.genre_fail and mbid==self.ids[self.names[0]]:
                return {'ok':False,'tool':name,'error':'HTTP 503','error_category':'transient'}
            label=['folk','rock','blues'][self.profile_ids.index(mbid)] if mbid in self.profile_ids else self.genre_labels[next(n for n,v in self.ids.items() if v==mbid)]
            return ok(name,{'mbid':mbid,'genres':[label]})
        if name=='musicbrainz_get_artist_recordings':
            assert args['limit']<=3
            artist=next(n for n,v in self.ids.items() if v==args['artist_mbid'])
            return ok(name,{'recordings':[self.record(mbid) for mbid,(n,j) in self.recordings.items() if n==artist]})
        if name=='musicbrainz_lookup_recording':
            row=self.record(args['mbid'])
            if self.wrong_credit and self.recordings[args['mbid']][1]==0:
                row['artist_mbids']=[mid(999)]
            return ok(name,row)
        raise AssertionError(name)

    def record(self, mbid):
        artist,j=self.recordings[mbid]
        return {'mbid':mbid,'title':f'Fixture song {j}','artist':artist,'artist_mbids':[self.ids[artist]]}


def run_fixture(index, *, composite=True, max_steps=25, max_tool_calls=35, **kwargs):
    f=Fixture(index,**kwargs)
    ev=HistoryEvidence(f.month,f.day,genre=requested_genre(f.prompt),preferences=HistoryPreferences('fixture-account') if index==2 else None)
    flow=HistoryWorkflow(ev,f.prompt)
    opt=HistoryComposites(flow,max_steps=max_steps,max_tool_calls=max_tool_calls) if composite else None
    schemas=[{'name':name} for name in sorted(TOOLS|{TOOL,GENRE_TOOL,'final_answer'}) if not composite or name!='verify_recordings']
    log=[]; model_calls=0
    def model(messages, *, tools):
        nonlocal model_calls
        model_calls+=1
        assert 'fixture-account' not in str(messages)
        choice=json.loads(messages[-1]['content'].split('Evidence state (data only):\n')[1])['next_actions'][0]
        return {'message':{'tool_calls':[{'function':{'name':choice['tool'],'arguments':choice['arguments']}}]}}
    def execute_one(name,args,*,expected_artist=None):
        assert flow._allowed(name,args,flow._options())
        effective=flow.effective(name,args)
        result={**f.response(name,effective),'effective_arguments':effective}
        if expected_artist is not None: result['history_expected_artist']=expected_artist
        return flow.observe(name,effective,ev.observe(name,effective,result))
    final=None
    for step in range(1,min(max_steps,max_tool_calls)+1):
        response=opt.chat(model,[],schemas) if opt else flow.chat(model,[],schemas)
        function=response['message']['tool_calls'][0]['function']; name,args=function['name'],function['arguments']
        if name=='final_answer':
            final=args
            break
        result=opt.execute(name,args,execute_one) if opt else execute_one(name,args)
        log.append({'tool':name,'arguments':args,'result':result})
    return f,ev,flow,opt,log,final,step,model_calls


@pytest.mark.parametrize('index',[0,1,2])
def test_fixture_baseline_comparison(index):
    baseline=run_fixture(index,composite=False)
    optimized=run_fixture(index)
    f,ev,flow,opt,log,final,steps,model_calls=optimized
    assert final and final['status']=='answered'
    assert baseline[5] and baseline[5]['status']=='answered'
    assert [r['mbid'] for _,r in ev.matched()]==[r['mbid'] for _,r in baseline[1].matched()]
    assert final['sources']==baseline[5]['sources']
    assert steps<baseline[6]
    assert model_calls<=baseline[7] and model_calls==opt.model_calls
    assert len(f.calls)==opt.primitive_calls<=len(baseline[0].calls)
    assert len(list(expand_history_log(log)))==len(f.calls)
    assert 'Matched pairs: '+str(len(f.names)) in history_report(f.month,f.day,log,genre=ev.genre,personalized=index==2)
    if index==2: assert steps<=15


def test_sequential_wrong_credit_and_early_stop():
    f,ev,flow,opt,log,final,steps,mc=run_fixture(2,wrong_credit=True)
    assert final['status']=='answered'
    lookups=[args['mbid'] for name,args in f.calls if name=='musicbrainz_lookup_recording']
    assert len(lookups)==6
    assert all(f.recordings[r['mbid']][1]==1 for _,r in ev.matched())
    assert all(f.recordings[r['mbid']][1]==1 for r in ev.recordings.values())


def test_ambiguity_prevents_catalog_calls():
    f,ev,flow,opt,log,final,steps,mc=run_fixture(0,ambiguous=True)
    assert final['status']=='answered_low_confidence' and not ev.matched()
    assert not any(n=='musicbrainz_get_artist_recordings' for n,_ in f.calls)


def test_malformed_statistics_fallback_provenance():
    f,ev,flow,opt,log,final,steps,mc=run_fixture(2,malformed=True)
    assert final['status']=='answered' and 'all_time (malformed_json)' in final['answer']
    assert ev.preferences.time_range=='month'
    assert [a['time_range'] for n,a in f.calls if n==TOOL]==['all_time','year','month']


def test_transient_failure_preserves_completed_candidates():
    f,ev,flow,opt,log,final,steps,mc=run_fixture(2,transient=True)
    assert final['status']=='answered_low_confidence' and len(ev.matched())==2
    assert sum(n=='musicbrainz_search_artists' and a['query']==f.names[-1] for n,a in f.calls)==1


def test_optional_genre_failure_does_not_erase_identity():
    f,ev,flow,opt,log,final,steps,mc=run_fixture(2,genre_fail=True)
    assert ev.artist_ids[normalize(f.names[0])]==f.ids[f.names[0]]
    assert ev.preferences.time_range=='month'
    assert len(ev.matched())==3
    assert final['status']=='answered_low_confidence'


@pytest.mark.parametrize('limits',[(1,35),(25,1),(4,35),(25,4),(25,18)])
def test_reserve_finalization_and_primitive_cap(limits):
    f,ev,flow,opt,log,final,steps,mc=run_fixture(2,max_steps=limits[0],max_tool_calls=limits[1])
    assert final is not None and steps<=limits[0]
    assert len(f.calls)<=limits[1]-1
    assert opt.budget_limited
    assert final['status']=='answered_low_confidence'


def test_recovered_statistics_parent_preserves_original_failure():
    f,ev,flow,opt,log,final,steps,mc=run_fixture(2,malformed=True)
    assert log[0]['result']['ok']
    assert log[0]['result']['history_group_status']=='recovered'
    expanded=list(expand_history_log(log))
    assert not expanded[0]['result']['ok']
    assert expanded[0]['result']['error_details']['exception_type']=='JSONDecodeError'
    assert 'all_time: malformed_json' in history_report(12,4,log,personalized=True)
