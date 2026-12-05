"""Offline tests; no Ollama, MusicBrainz or Wikipedia requests."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_ablation as runner
import analyze_ablation as analysis


def test_schedule():
    a=runner.schedule(5,391,list(runner.CONFIGS),list(runner.GOLDENS))
    assert len(a)==len(set(a))==45
    assert a==runner.schedule(5,391,list(runner.CONFIGS),list(runner.GOLDENS))
    assert a!=runner.schedule(5,392,list(runner.CONFIGS),list(runner.GOLDENS))
    for i in range(5): assert {r for _,_,r in a[9*i:9*i+9]}=={i+1}


def test_configuration_flags(tmp_path):
    a,b,c=[runner.command(tmp_path,'G3',k,25,35) for k in 'ABC']
    assert '--history-composites' not in a and '--history-composites' in b and '--history-composites' in c
    assert '--disable' in b and '--disable' not in c
    assert all(x[-1]==a[-1] and 'December 4' in x[-1] for x in (a,b,c))


def fixture(tmp_path,config='C',golden='G2',batch=False,complete=True,matching=1):
    month,day,target=runner.GOLDENS[golden][1:]
    m=dict(golden=golden,config=config,repetition=1,expected_month=month,expected_day=day,target_pairs=target,returncode=0,state='finished',wall_seconds=3)
    (tmp_path/'run.json').write_text(json.dumps(m))
    e=[]
    def add(event,**kw): e.append(dict(event=event,run_id='fixture',timestamp=len(e),**kw))
    add('plan_config',enabled=config=='C')
    add('tools_available',model='fixture-model')
    if config=='C':
        add('plan_attempt',status='started');add('plan_attempt',status='ok');add('plan_complete',complete=complete,revisions=1)
    add('ollama_metrics',prompt_eval_count=10,eval_count=2,elapsed_s=.1)
    add('tool_call',tool='verify_recordings' if batch else 'wikipedia_summary',cache_hit=False)
    add('final',step=2,tool_calls=2)
    if config!='A':add('history_composite_metrics',primitive_reads=1,actual_model_calls=1,agent_steps=2,logical_tool_calls=2,reserved_finalization=False)
    if golden=='G3':add('history_personalization',status='available',matched_artists=matching)
    add('history_evidence',month=month,day=day,verified_events=target,matched_recordings=target,source_count=2)
    add('turn_result',status='answered',confidence='medium')
    (tmp_path/'trace.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in e))
    log=[dict(prompt_eval_count=20,eval_count=5,elapsed_s=.3)] if config=='C' else []
    log.append(dict(prompt_eval_count=10,eval_count=2,elapsed_s=.1))
    (tmp_path/'stderr.txt').write_text(''.join('Ollama inference: '+repr(x)+'\n' for x in log))
    return m


def test_planner_metrics_included(tmp_path):
    fixture(tmp_path)
    r=analysis.measure(tmp_path)
    assert r['success'] and r['total_llm_calls']==2 and r['prompt_tokens']==30
    assert r['planner_prompt_tokens']==20 and r['revisions']==1
    assert r['primitive_reads']==1


def test_missing_log_is_not_zero_tokens(tmp_path):
    fixture(tmp_path);(tmp_path/'stderr.txt').unlink()
    r=analysis.measure(tmp_path)
    assert r['success'] and r['total_llm_calls']==2 and r['prompt_tokens'] is None


def test_failed_plan(tmp_path):
    fixture(tmp_path,complete=False)
    assert not analysis.measure(tmp_path)['success']


def test_noncomposite_batch_unknown(tmp_path):
    fixture(tmp_path,config='A',batch=True)
    r=analysis.measure(tmp_path)
    assert r['success'] and r['primitive_reads'] is None and r['batch_read_count_unknown']


def test_personalization_required(tmp_path):
    fixture(tmp_path,golden='G3',matching=2)
    assert not analysis.measure(tmp_path)['success']


def test_missing_trace_retained(tmp_path):
    fixture(tmp_path);(tmp_path/'trace.jsonl').unlink()
    r=analysis.measure(tmp_path)
    assert not r['success'] and r['trace_error']=='missing_trace' and r['total_llm_calls'] is None


def test_summary_missing_counts(tmp_path):
    fixture(tmp_path);a=analysis.measure(tmp_path);b={**a,'repetition':2,'success':False,'primitive_reads':None}
    s=analysis.summarize([a,b])[0]
    assert s['successes']==1 and s['runs']==2 and s['primitive_reads_n']==1 and s['primitive_reads_mean']==1 and s['primitive_reads_sd'] is None


def test_runner_subprocess_and_trace(tmp_path):
    root=tmp_path/'repo';(root/'src/code').mkdir(parents=True);(root/'traces').mkdir()
    (root/'src/code/agent.py').write_text("from pathlib import Path\nimport json\nPath('traces/test.jsonl').write_text(json.dumps({'event':'turn_result','run_id':'test','timestamp':1})+'\\n')\nprint('fake result')\n")
    out=tmp_path/'output';out.mkdir()
    m=runner.run_one(root,out,'G2','B',1,SimpleNamespace(max_steps=25,max_tool_calls=35,timeout=5))
    assert m['returncode']==0 and m['state']=='finished'
    assert (out/'G2_B_01/trace.jsonl').exists() and (out/'G2_B_01/stdout.txt').read_text().strip()=='fake result'
