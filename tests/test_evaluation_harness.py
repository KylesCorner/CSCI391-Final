"""Offline tests for the 0H harness; no model/provider or user memory needed."""
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import zlib

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import evaluate_agent as e


def test_recovered_benchmark_is_exact_archive_member():
    assert zlib.crc32(e.REQUESTS.read_bytes()) == 0xc1596f13
    assert hashlib.sha256(e.REQUESTS.read_bytes()).hexdigest() == '1190eefcc814d501bac9e28e5cbac6593c14ebc182e2ec80711aa6505a0fc6a0'
    assert len(e.requests()) == 30


def test_complete_plan_and_variance_design():
    from collections import Counter
    jobs=e.job_plan(e.requests(),'all',True)
    assert Counter(j['suite'] for j in jobs)=={'offline':11,'setup':1,'functional':30,'variance':10,'memory':5,'ablations':60}
    baseline=[j for j in jobs if j['suite'] in {'functional','variance'}]
    assert len(baseline)==40
    for rid in e.VARIANCE:
        assert sorted(j['repetition'] for j in baseline if j['request_id']==rid)==[1,2,3]
    assert len({j['id'] for j in jobs})==117
    assert all(j['kind']=='fixture' and j['fault']=='provider-unavailable' and j['comparison_note'] for j in baseline if j['request_id']=='F08')


def test_ablation_pairs_hold_other_controls_constant():
    jobs=e.job_plan(e.requests(),'ablations',True)
    arms=[j for j in jobs if j['suite']=='ablations']
    for pair in {j['pair'] for j in arms}:
        on,off=(next(j for j in arms if j['pair']==pair and j['arm']==a) for a in ('on','off'))
        assert set(off['disable'])-set(on['disable'])=={on['component']}
        assert set(on['disable'])<=set(off['disable'])
        assert on['prompt']==off['prompt'] and on.get('seed')==off.get('seed') and on.get('prelude')==off.get('prelude')
        if on['component']=='history-composites': assert 'planning' in on['disable']
        if on['component']=='compression': assert on['threshold']==off['threshold']==.2 and len(on['prelude'])==4


@pytest.mark.parametrize('suite',['all','functional','variance','memory','ablations'])
def test_live_requires_explicit_opt_in(suite):
    with pytest.raises(ValueError,match='--live'):
        e.job_plan(e.requests(),suite,False)


def test_standalone_variance_has_all_fifteen_replicates():
    jobs=e.job_plan(e.requests(),'variance',True)
    assert len([j for j in jobs if j['suite']=='variance'])==15


def test_offline_subprocess_environment_never_enables_live_tests(monkeypatch):
    monkeypatch.setenv('RUN_OPENAI_AGENT_LIVE','1')
    monkeypatch.setenv('RUN_WIKIPEDIA_LIVE','1')
    monkeypatch.setenv('OPENAI_API_KEY','fixture-secret')
    monkeypatch.setenv('LISTENBRAINZ_TOKEN','fixture-token')
    env=e.child_env(True)
    assert 'RUN_OPENAI_AGENT_LIVE' not in env and 'RUN_WIKIPEDIA_LIVE' not in env
    assert 'OPENAI_API_KEY' not in env and 'LISTENBRAINZ_TOKEN' not in env
    assert env['PYTHON_DOTENV_DISABLED']=='1' and env['ENCORE_USER_ID']=='fixture-account'
    assert os.environ['RUN_OPENAI_AGENT_LIVE']=='1'  # parent untouched


def test_credential_redaction_preserves_long_ordinary_answer(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','fixture-super-secret')
    text='x'*4000+'fixture-super-secret'
    assert e.safe_text(text)=='x'*4000+'[redacted]'
    assert e.redact({'token':'abc','answer':text})['token']=='[redacted]'


def test_tool_evidence_is_not_success_status():
    r={'required_tools_any':['get_recent_listens'],'required_tools_all':['verify_recordings'],'forbidden_tools':['delete_playlist'],'allowed_statuses':['answered']}
    log=[{'tool':'listenbrainz_recent_listens','result':{'ok':True}}, {'tool':'delete_playlist','result':{'ok':False}}]
    c=e.tool_checks(r,'answered',log)
    assert c['allowed_status'] and c['required_any_observed']
    assert c['required_all_missing']==['verify_recordings']
    assert c['forbidden_attempted']==['delete_playlist'] and c['forbidden_succeeded']==[]


def test_recording_sources_only_verified_with_successful_batch_evidence():
    a='11111111-1111-4111-8111-111111111111'; b='22222222-2222-4222-8222-222222222222'
    result=SimpleNamespace(answer=f'Title {a}',sources=['https://musicbrainz.org/recording/'+a,'https://musicbrainz.org/recording/'+b,'https://musicbrainz.org/artist/'+b],
                           status=SimpleNamespace(value='answered'),steps=2,used_openai=False,
                           tool_log=[{'tool':'verify_recordings','result':{'ok':True,'data':{'recordings':[{'mbid':a}]}}}],
                           final_answer={'answer':f'Title {a}','status':'answered','confidence':'high','sources':['https://musicbrainz.org/recording/'+a,'https://musicbrainz.org/recording/'+b]})
    out=e.result_record(result,[],{},[{'wall_s':.2,'prompt_eval_count':20,'eval_count':4}],.3)
    assert out['verified_recording_mbids']==[a]
    assert out['recording_sources_not_batch_verified']==[b]
    assert out['input_tokens_reported']==20 and out['token_metrics_calls']==1


def test_expanded_generator_evidence_is_reusable(monkeypatch):
    """Exercise the actual lazy return contract even without Encore installed."""
    from types import ModuleType
    a = '11111111-1111-4111-8111-111111111111'
    b = '22222222-2222-4222-8222-222222222222'
    source = 'https://musicbrainz.org/recording/' + a
    expanded = [
        {'tool': 'musicbrainz_get_artist_recordings', 'result': {'ok': True}},
        {'tool': 'verify_recordings', 'result': {'ok': True, 'data': {'recordings': [{'mbid': a}]}}},
        {'tool': 'verify_recordings', 'result': {'ok': False, 'data': {'recordings': [{'mbid': b}]}}},
    ]
    original = [{'tool': 'fixture_composite', 'result': {'ok': True}}]
    module = ModuleType('history_composites')

    def expand_history_log(log):
        assert log == original
        yield from expanded

    module.expand_history_log = expand_history_log
    monkeypatch.setitem(sys.modules, 'history_composites', module)
    result = SimpleNamespace(answer=f'Title {a}', sources=[source],
                             status=SimpleNamespace(value='answered'), steps=1,
                             used_openai=False, tool_log=original,
                             final_answer={'status': 'answered', 'answer': f'Title {a}',
                                           'confidence': 'high', 'sources': [source]})
    spec = {'required_tools_all': ['verify_recordings', 'search_recordings']}
    out = e.result_record(result, [], spec, [], .3)
    assert out['logical_tool_calls'] == 1
    assert out['expanded_tool_calls'] == 3
    assert out['verified_recording_mbids'] == [a]
    assert out['recording_sources_not_batch_verified'] == []
    assert out['successful_tools'] == ['musicbrainz_get_artist_recordings', 'verify_recordings']
    assert out['tool_checks']['required_all_missing'] == []
    assert out['tool_observations'] == expanded
    assert result.tool_log == original
    json.dumps(out)


def sample(run, spec, *, mechanical=None, answer='An answer.', token_count=100):
    final={'status':'answered','answer':answer,'confidence':'high','wall_s':1.2,'steps':3,'used_openai':False,'verified_recording_mbids':[],'recording_sources_not_batch_verified':[]}
    totals={'wall_s':2.0,'steps':4,'logical_tool_calls':4,'llm_calls':3,'input_tokens_reported':token_count,'output_tokens_reported':20,'token_metrics_calls':3,'llm_elapsed_s':1.0,'retries':0,'compression_events':1,'compression_saved_estimate':50}
    r=dict(id=spec['id'],suite=spec['suite'],execution='completed',final=final,turns=[final],session_totals=totals,attempt='jobs/'+spec['id']+'/attempt-0001',job_wall_s=2.3)
    if mechanical is not None: r['mechanical_pass']=mechanical
    e.dump(run/'jobs'/spec['id']/'result.json',r)


def test_report_keeps_ungraded_separate_and_preserves_manual_grade(tmp_path):
    spec={'id':'functional-H01-r1','suite':'functional','request_id':'H01','prompt':'Test','expected':'Test','review':'manual'}
    sample(tmp_path,spec)
    summary=e.report(tmp_path,[spec])
    assert summary['groups']['functional']['graded_accuracy'] is None
    grades=list(csv.DictReader((tmp_path/'grades.csv').open()))
    grades[0].update(correct='1',notes='Verified evidence')
    e.csv_write(tmp_path/'grades.csv',['id','result_sha256','correct','notes'],grades)
    assert e.report(tmp_path,[spec])['groups']['functional']['graded_accuracy']==1
    # New result hash must invalidate old manual grade.
    sample(tmp_path,spec,answer='Different answer')
    assert e.report(tmp_path,[spec])['groups']['functional']['graded_accuracy'] is None


def test_mechanical_rubric_only_auto_grades_original_mechanical_task(tmp_path):
    spec={'id':'functional-F09-r1','suite':'functional','request_id':'F09','review':'mechanical'}
    sample(tmp_path,spec,mechanical=True)
    assert e.report(tmp_path,[spec])['groups']['functional']['graded_accuracy']==1


def test_paired_report_uses_full_session_not_final_turn(tmp_path):
    a={'id':'on','suite':'ablations','component':'compression','pair':'compression-01','arm':'on'}
    b={'id':'off','suite':'ablations','component':'compression','pair':'compression-01','arm':'off'}
    sample(tmp_path,a,token_count=100); sample(tmp_path,b,token_count=300)
    assert e.report(tmp_path,[a,b])['paired_ablations_completed']==1
    assert e.read_json(tmp_path/'paired_ablations.json')[0]['on_minus_off']['input_tokens']==-200


def test_worker_command_records_json_and_preserves_attempts(tmp_path,monkeypatch):
    spec={'id':'offline-command','suite':'offline','kind':'command','command':['fixture.py']}
    def run(command,cwd,timeout,log_path,**kwargs):
        assert kwargs['offline'] is True
        log_path.write_text('{"test": 123}')
        return 0,False
    monkeypatch.setattr(e,'run_process',run)
    r=e.run_job(tmp_path,spec,10)
    assert r['benchmark']=={'test':123}
    r2=e.run_job(tmp_path,spec,10)
    assert r['attempt']!=r2['attempt']
    assert (tmp_path/r['attempt']/'process.log').exists()


def test_process_timeout_is_bounded(tmp_path):
    code,timed=e.run_process([sys.executable,'-c','import time; time.sleep(30)'],tmp_path,.1,tmp_path/'process.log',offline=True)
    assert timed and code!=0


def test_main_resume_skips_completed_and_refuses_manifest_change(tmp_path,monkeypatch):
    run=tmp_path/'run'; calls=[]
    def fake_run(path,spec,timeout):
        calls.append(spec['id'])
        result={'execution':'completed','id':spec['id'],'suite':spec['suite'],'attempt':'mock','job_wall_s':.1}
        e.dump(path/'jobs'/spec['id']/'result.json',result)
        return result
    monkeypatch.setattr(e,'run_job',fake_run)
    monkeypatch.setattr(e,'source_fingerprint',lambda:'stable')
    monkeypatch.setattr(e,'git',lambda *a: 'commit' if a[0]=='rev-parse' else '')
    monkeypatch.setattr(sys,'argv',['evaluate_agent.py','--out',str(run)])
    assert e.main()==0 and len(calls)==11
    monkeypatch.setattr(sys,'argv',['evaluate_agent.py','--resume',str(run)])
    assert e.main()==0 and len(calls)==11
    monkeypatch.setattr(sys,'argv',['evaluate_agent.py','--resume',str(run),'--max-steps','5'])
    with pytest.raises(SystemExit): e.main()


def test_csv_formula_prefix_is_escaped(tmp_path):
    p=tmp_path/'data.csv'; e.csv_write(p,['answer'],[{'answer':'=HYPERLINK("https://example.org")'}])
    assert list(csv.DictReader(p.open()))[0]['answer'].startswith("'=")
