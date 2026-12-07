#!/usr/bin/env python3
"""6D paired local-only evaluation; independent of the frozen 0H harness."""
from __future__ import annotations
import argparse
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import statistics
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / 'evals/ensemble_requests.json'
SCRIPT = Path(__file__).resolve()
ARMS = ('single_agent', 'multi_agent')
STAGES = ('research', 'matching', 'curation')


def read(path):
    return json.loads(Path(path).read_text())


def write(path, obj):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n')
    os.replace(tmp, path)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprint():
    paths = [SCRIPT, CASES, ROOT/'pyproject.toml', ROOT/'uv.lock']
    paths += list((ROOT/'src/code').rglob('*.py')) + list((ROOT/'prompts').rglob('*.md'))
    return {str(p.relative_to(ROOT)): digest(p) for p in sorted(set(paths)) if p.is_file()}


def config_fingerprint():
    # Do not persist account identifiers, addresses, or credentials. The hash
    # detects configuration drift; it is not a guarantee of server identity.
    from dotenv import dotenv_values
    env = {**dotenv_values(ROOT/'.env'), **os.environ}
    keys = ('OLLAMA_MODEL','OLLAMA_BASE_URL','OLLAMA_EMBED_MODEL','OLLAMA_READ_TIMEOUT',
            'OLLAMA_CONNECT_TIMEOUT','LISTENBRAINZ_USER','WIKIPEDIA_TIMEZONE')
    return hashlib.sha256(json.dumps({k:env.get(k) for k in keys}, sort_keys=True).encode()).hexdigest()


def jobs(cases, repeats):
    out = []
    for rep in range(1, repeats+1):
        for idx, case in enumerate(cases):
            # Counterbalance order, rather than always letting the same arm warm caches.
            arms = ARMS if (rep+idx)%2 else ARMS[::-1]
            for arm in arms:
                out.append({'id':f'{case["id"]}-r{rep}-{arm}', 'case':case['id'], 'repeat':rep,
                            'arm':arm,'prompt':case['prompt'],'expected':case['expected']})
    return out


def private_dir(path):
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError(f'Use a private directory (0700): {path}')
    return path


def traces(path):
    rows=[]
    for file in sorted(Path(path).glob('*.jsonl')):
        for line in file.read_text().splitlines():
            if line.strip(): rows.append(json.loads(line))
    return rows


def trace_counts(rows):
    c=Counter(r.get('event') for r in rows)
    return {'mcp_calls':c['mcp_call'], 'mcp_errors':sum(r.get('event')=='mcp_call' and r.get('status') in {'error','failed','timeout'} for r in rows),
            'plan_revisions':c['plan_revision'], 'validator_revisions':c['validator_revision'],
            'retries':c['provider_retry'], 'agent_messages':c['agent_msg'],
            'agent_fallbacks':sum(r.get('event')=='agent_model_call' and r.get('status')=='fallback' for r in rows),
            'agent_selected_actions':sum(r.get('event')=='agent_model_call' and r.get('status')=='accepted' for r in rows),
            'validator_outcomes':[r.get('outcome') for r in rows if r.get('event')=='validator_outcome'],
            'trace_events':dict(c)}


def resume_checks(before, after, rows, run_id):
    scoped=[r for r in rows if r.get('run_id')==run_id]
    return {'research_checkpoint_preserved': 'research' in before and before['research']==after.get('research'),
            'matching_was_incomplete': 'matching' not in before,
            'resume_event': any(r.get('event')=='resume' and r.get('stage')=='matching' for r in scoped),
            'no_research_replay': not any(r.get('stage')=='research' and r.get('event') in {'agent_step','tool_call'} for r in scoped),
            'research_received_from_checkpoint': any(r.get('event')=='agent_msg' and r.get('stage')=='research' and r.get('direction')=='receive_checkpoint' and r.get('status')=='accepted' for r in scoped)}


def snapshot(path, run_id):
    with sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True) as db:
        row=db.execute('SELECT steps,tool_calls,max_steps,max_tool_calls FROM runs WHERE run_id=?',(run_id,)).fetchone()
        if row is None: raise ValueError('checkpoint run not found')
        return dict(stages=dict(db.execute('SELECT stage,message FROM stages WHERE run_id=?',(run_id,))),steps=row[0],tool_calls=row[1],max_steps=row[2],max_tool_calls=row[3])


def worker(run, jobdir, spec, settings, *, interrupt=False, resume_id=None):
    # Import live repository only inside worker. Every job gets a fresh process,
    # local memory DB and private checkpoint DB; no writes to the user's account.
    sys.path.insert(0,str(ROOT/'src/code'))
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    if read(run/'manifest.json')['config_fingerprint'] != config_fingerprint():
        raise RuntimeError('Model/account configuration changed')
    os.environ['ENCORE_USER_ID']='encore-6d-'+spec['id']
    # Empty value prevents subsequent default dotenv loading from restoring the key.
    os.environ['OPENAI_API_KEY']=''
    os.environ['OLLAMA_NUM_CTX']=str(settings['context'])
    os.chdir(jobdir)
    from brainz import BrainzTools
    from music_tools import MusicTools
    from tool_result import ToolFailure
    from llm import LLM
    from agent import EncoreAgent
    from ensemble.supervisor import Supervisor
    from episodic import OllamaEmbedder
    from semantic import SemanticStore
    from working_memory import CompressionConfig
    from history_composites import expand_history_log

    class ReadOnlyBrainz(BrainzTools):
        def listenbrainz_post(self,*a,**kw):
            raise ToolFailure('6D evaluation transport prohibits remote writes','fatal')

    calls=[]
    class MeteredLLM(LLM):
        _depth=0
        def __init__(self,provider):
            if provider!='ollama': raise RuntimeError('Commercial inference prohibited')
            super().__init__(provider)
        def _measure(self,method,fn,*a,**kw):
            if self._depth: return fn(*a,**kw)
            self._depth+=1; start=time.monotonic(); status='error'; self.last_metrics={}
            try:
                value=fn(*a,**kw); status='ok'; return value
            finally:
                self._depth-=1
                raw=self.last_metrics or {}
                calls.append({'method':method,'status':status,'wall_s':time.monotonic()-start,**{k:raw[k] for k in ('prompt_eval_count','eval_count','num_ctx') if type(raw.get(k)) in (int,float)}})
        def chat(self,*a,**kw): return self._measure('chat',super().chat,*a,**kw)
        def generate(self,*a,**kw): return self._measure('generate',super().generate,*a,**kw)

    start=time.monotonic()
    with ReadOnlyBrainz() as brainz:
        local=MeteredLLM('ollama')
        music=MusicTools(brainz,memory_path=jobdir/'memory.sqlite3',user_id=os.environ['ENCORE_USER_ID'])
        try:
            index=None
            if settings['semantic']:
                target=jobdir/'semantic.sqlite3'
                if not target.exists(): shutil.copyfile(run/'semantic.sqlite3',target)
                index=SemanticStore(target,OllamaEmbedder(local.base_url,os.getenv('OLLAMA_EMBED_MODEL','nomic-embed-text')))
            with EncoreAgent(local=local,brainz=brainz,music=music,approve=lambda *_:False,
                    max_steps=settings['max_steps'],max_tool_calls=settings['max_tool_calls'],
                    history_composites=True,planning=True,validator=True,semantic=index,
                    enable_episodic=True,working_memory=CompressionConfig()) as agent:
                trace_path=agent.trace.path.resolve()
                agent.trace.emit('runtime_mode',mode='online',provider='live',inference='local_only',writes='denied')
                if interrupt:
                    original=agent.trace.emit
                    def emit(event,**fields):
                        original(event,**fields)
                        if event=='agent_step' and fields.get('stage')=='matching' and fields.get('phase')=='act':
                            # Budget charge has committed and research is durable.
                            # Pause exactly at a controlled boundary, then parent SIGKILLs us.
                            write(jobdir/'interrupt_ready.json',{'run_id':fields['run_id'],'trace_file':str(trace_path.relative_to(jobdir))})
                            while True: time.sleep(1)
                    agent.trace.emit=emit
                supervisor=Supervisor(agent,checkpoint_path=jobdir/'checkpoints'/'ensemble.sqlite3',enabled=spec['arm']=='multi_agent',judge='local')
                result=supervisor.resume(resume_id,allow_cloud=False) if resume_id else supervisor.ask(spec['prompt'],allow_cloud=False)
                meta=supervisor.last_metadata or {'architecture':'single_agent','steps':result.steps}
                if meta['architecture']!=spec['arm']: raise RuntimeError('Unexpected architecture (routing fallback)')
                if result.used_openai: raise RuntimeError('Unexpected commercial inference')
                logical=list(result.tool_log)
                expanded=list(expand_history_log(logical))
                # Exclude synthetic finalization from provider-read comparison.
                reads=[r for r in expanded if r.get('tool') not in {'final_answer','consult_openai'}]
                # Ensemble logical reads persist across resume; normal paired jobs are fresh.
                read_count=meta.get('tool_calls',len(reads))
                rows=traces(trace_path.parent)
                if resume_id: rows=[json.loads(s) for s in trace_path.read_text().splitlines() if s.strip()]
                trace_summary=trace_counts(rows)
                out={**result.final_answer,'execution':'completed','architecture':meta['architecture'],
                     'run_id':meta.get('run_id'),'resumed':bool(resume_id),'steps':result.steps,'wall_s':time.monotonic()-start,
                     'provider_reads':read_count,'logical_tool_calls':sum(r.get('tool')!='final_answer' for r in logical),
                     'model_calls':len(calls),'input_tokens':sum(c.get('prompt_eval_count',0) for c in calls),
                     'output_tokens':sum(c.get('eval_count',0) for c in calls),
                     'token_metrics_calls':sum('prompt_eval_count' in c and 'eval_count' in c for c in calls),
                     'inference_s':sum(c['wall_s'] for c in calls),'model_metrics':calls,'model':local.model,
                     'cloud_cost_usd':0,'used_openai':False,'trace_file':str(trace_path.relative_to(jobdir)),
                     'completed_stages':meta.get('completed_stages',[]),'trace':trace_summary,
                     'successful_tools':sorted({r['tool'] for r in reads if r.get('result',{}).get('ok') is True}),
                     'mcp_calls':trace_summary['mcp_calls'],'mcp_errors':trace_summary['mcp_errors'],
                     'plan_revisions':trace_summary['plan_revisions'],'validator_revisions':trace_summary['validator_revisions'],
                     'agent_fallbacks':trace_summary['agent_fallbacks'],'agent_selected_actions':trace_summary['agent_selected_actions'],
                     'recording_sources':sorted({u for u in result.sources if u.startswith('https://musicbrainz.org/recording/')}),
                     'wikipedia_sources':sorted({u for u in result.sources if u.startswith('https://en.wikipedia.org/wiki/')})}
                return out
        finally:
            music.close(); local.close()


def launch(run, jobdir, spec, settings, *, interrupt=False, resume_id=None):
    # Job metadata is written by parent, not accepted as arbitrary CLI input.
    write(jobdir/'spec.json',spec)
    cmd=[sys.executable,str(SCRIPT),'--worker',str(run),str(jobdir)]
    if interrupt: cmd+=['--interrupt-worker']
    if resume_id: cmd+=['--resume-id',resume_id]
    log=jobdir/('resume.log' if resume_id else 'process.log')
    with log.open('w') as stream:
        proc=subprocess.Popen(cmd,stdout=stream,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,cwd=ROOT,start_new_session=True)
        deadline=time.monotonic()+settings['timeout']
        try:
            if interrupt:
                ready=jobdir/'interrupt_ready.json'
                while proc.poll() is None and not ready.exists() and time.monotonic()<deadline: time.sleep(.1)
                if ready.exists() and proc.poll() is None:
                    os.killpg(proc.pid,signal.SIGKILL); proc.wait(); return {'execution':'interrupted','returncode':proc.returncode}
                return {'execution':'interrupt_not_reached','returncode':proc.poll()}
            try: code=proc.wait(timeout=max(0,deadline-time.monotonic()))
            except subprocess.TimeoutExpired: return {'execution':'timeout'}
            result=jobdir/('resume_result.json' if resume_id else 'result.json')
            if code==0 and result.is_file(): return read(result)
            return {'execution':'error','returncode':code}
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGKILL); proc.wait()


def grade_rows(run, plan):
    path=run/'grades.csv'
    existing={}
    if path.exists():
        with path.open(newline='') as f: existing={r['job_id']:r for r in csv.DictReader(f)}
    rows=[]
    for job in plan:
        prior=existing.get(job['id'],{})
        value=prior.get('correct','').strip()
        if value not in {'','0','1'}: raise ValueError(f'Invalid grade for {job["id"]}')
        rows.append({'job_id':job['id'],'case':job['case'],'arm':job['arm'],'correct':value,'notes':prior.get('notes','')})
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    return {r['job_id']:r['correct'] for r in rows}


def report(run):
    manifest=read(run/'manifest.json'); plan=manifest['jobs']; grades=grade_rows(run,plan)
    results=[]
    for job in plan:
        path=run/'jobs'/job['id']/'result.json'; r=read(path) if path.exists() else {'execution':'not_run'}
        results.append({**job,**r,'correct':grades[job['id']]})
    fields=['id','case','repeat','arm','execution','status','confidence','correct','wall_s','steps','provider_reads','model_calls','input_tokens','output_tokens','inference_s','cloud_cost_usd','mcp_calls','mcp_errors','plan_revisions','validator_revisions','agent_fallbacks','agent_selected_actions','token_metrics_calls','trace_file']
    with (run/'results.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(results)
    pairs=[]; grouped={}
    for r in results: grouped.setdefault((r['case'],r['repeat']),{})[r['arm']]=r
    for (case,rep), arms in grouped.items():
        a,b=(arms[x] for x in ARMS)
        if a['execution']!= 'completed' or b['execution']!='completed': continue
        delta={k:b[k]-a[k] for k in ('wall_s','provider_reads','model_calls','input_tokens','output_tokens') if k in a and k in b}
        pairs.append({'case':case,'repeat':rep,'delta_multi_minus_single':delta,'correct_delta':int(b['correct'])-int(a['correct']) if a['correct'] and b['correct'] else None})
    summary={'scheduled':len(plan),'completed':sum(r['execution']=='completed' for r in results),'complete_pairs':len(pairs),'arms':{}}
    for arm in ARMS:
        rr=[r for r in results if r['arm']==arm and r['execution']=='completed']; graded=[r for r in rr if r['correct']!='']
        summary['arms'][arm]={'completed':len(rr),'graded':len(graded),'correct':sum(int(r['correct']) for r in graded),'accuracy':sum(int(r['correct']) for r in graded)/len(graded) if graded else None,'mean_wall_s':statistics.mean(r['wall_s'] for r in rr) if rr else None,'mean_provider_reads':statistics.mean(r['provider_reads'] for r in rr) if rr else None,
                              'mean_model_calls':statistics.mean(r['model_calls'] for r in rr) if rr else None}
    summary['paired_graded']=sum(p['correct_delta'] is not None for p in pairs)
    summary['paired_correct_delta']=sum(p['correct_delta'] for p in pairs if p['correct_delta'] is not None) if summary['paired_graded'] else None
    write(run/'paired.json',pairs);write(run/'summary.json',summary)
    lines=['# Milestone 6D paired evaluation','',f"Completed {summary['completed']}/{summary['scheduled']} jobs; {len(pairs)} complete pairs; {summary['paired_graded']} manually graded pairs.",'','| Arm | Completed | Correct / graded | Accuracy (0–1) | Mean wall s | Mean reads |','|---|---:|---:|---:|---:|---:|']
    def fmt(v): return '—' if v is None else f'{v:.2f}'
    for arm,s in summary['arms'].items(): lines.append(f"| {arm} | {s['completed']} | {s['correct']} / {s['graded']} | {fmt(s['accuracy'])} | {fmt(s['mean_wall_s'])} | {fmt(s['mean_provider_reads'])} |")
    lines+=['','Correctness is manual; status/confidence and number of sources are not grades. Paired differences are in paired.json. Incomplete pairs are excluded from differences. Live provider state, fixed-DAG versus dynamic planning and narrower ensemble personalization limit causal attribution. This is not an isolated change in agent count.','']
    (run/'report.md').write_text('\n'.join(lines))
    return summary


def interruption(run, settings):
    d=private_dir(run/'interruption')
    if (d/'acceptance.json').exists(): return read(d/'acceptance.json')
    if (d/'interrupt_ready.json').exists(): raise ValueError('Existing interrupted demonstration: use a new evaluation directory rather than replaying')
    spec={'id':'interruption','arm':'multi_agent','prompt':read(CASES)['requests'][1]['prompt']}
    stop=launch(run,d,spec,settings,interrupt=True)
    if stop['execution']!='interrupted':
        result={'passed':False,'interruption':stop};write(d/'acceptance.json',result);return result
    ready=read(d/'interrupt_ready.json'); rid=ready['run_id']; db=d/'checkpoints'/'ensemble.sqlite3'
    before=snapshot(db,rid)
    resumed=launch(run,d,spec,settings,resume_id=rid)
    after=snapshot(db,rid)
    rows=[]
    if resumed.get('trace_file'):
        rows=[json.loads(s) for s in (d/resumed['trace_file']).read_text().splitlines() if s.strip()]
    checks=resume_checks(before['stages'],after['stages'],rows,rid)
    checks.update({'process_killed':stop['returncode']==-9,'steps_retained':after['steps']>=before['steps'],
                   'reads_retained':after['tool_calls']>=before['tool_calls'],'limits_unchanged':all(before[k]==after[k] for k in ('max_steps','max_tool_calls')),
                   'resumed_process_completed':resumed['execution']=='completed','matching_completed': 'matching' in after['stages']})
    result={'passed':all(checks.values()),'run_id':rid,'checks':checks,'before':{k:v for k,v in before.items() if k!='stages'},'after':{k:v for k,v in after.items() if k!='stages'},'interrupted_trace':ready['trace_file'],'resumed_trace':resumed.get('trace_file'),'resumed_status':resumed.get('status')}
    write(d/'acceptance.json',result);return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--out',type=Path); mode.add_argument('--resume',type=Path); mode.add_argument('--report-only',type=Path); mode.add_argument('--worker',nargs=2,type=Path,help=argparse.SUPPRESS)
    p.add_argument('--live',action='store_true');p.add_argument('--semantic-index',type=Path);p.add_argument('--without-semantic',action='store_true');p.add_argument('--repeats',type=int,default=1);p.add_argument('--context',type=int,default=16384);p.add_argument('--max-steps',type=int,default=35);p.add_argument('--max-tool-calls',type=int,default=35);p.add_argument('--timeout',type=int,default=900);p.add_argument('--interruption',action='store_true');p.add_argument('--interrupt-worker',action='store_true',help=argparse.SUPPRESS);p.add_argument('--resume-id',help=argparse.SUPPRESS)
    args=p.parse_args(argv);os.umask(0o077)
    if args.worker:
        run,d=map(Path.resolve,args.worker); m=read(run/'manifest.json'); spec=read(d/'spec.json')
        result=worker(run,d,spec,m['settings'],interrupt=args.interrupt_worker,resume_id=args.resume_id)
        write(d/('resume_result.json' if args.resume_id else 'result.json'),result);return
    if args.report_only:
        print(json.dumps(report(private_dir(args.report_only.resolve())),indent=2));return
    if not args.live: p.error('Live provider reads require explicit --live')
    if args.resume:
        run=private_dir(args.resume.resolve());m=read(run/'manifest.json')
        if m['fingerprint']!=fingerprint(): p.error('Source fingerprint changed; start a new run')
        if m['config_fingerprint']!=config_fingerprint(): p.error('Model/account configuration changed; start a new run')
        settings=m['settings']
        if settings['semantic'] and digest(run/'semantic.sqlite3')!=m['index_sha256']: p.error('Semantic snapshot changed')
    else:
        if min(args.repeats,args.context,args.max_steps,args.max_tool_calls,args.timeout)<1:p.error('Positive repeats and budgets required')
        if bool(args.semantic_index)==args.without_semantic:p.error('Provide --semantic-index from 0H, or explicitly use --without-semantic')
        if args.semantic_index and not args.semantic_index.is_file(): p.error('Semantic index file not found')
        run=args.out.resolve()
        if run.exists():p.error('Output directory already exists; use --resume')
        private_dir(run)
        settings={'context':args.context,'max_steps':args.max_steps,'max_tool_calls':args.max_tool_calls,'timeout':args.timeout,'semantic':not args.without_semantic}
        m={'version':1,'settings':settings,'jobs':jobs(read(CASES)['requests'],args.repeats),'fingerprint':fingerprint(),'config_fingerprint':config_fingerprint()}
        if settings['semantic']:
            # Use SQLite backup rather than copying a live WAL-mode database.
            with sqlite3.connect(args.semantic_index.resolve().as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(run/'semantic.sqlite3') as dst: src.backup(dst)
            m['index_sha256']=digest(run/'semantic.sqlite3')
        write(run/'manifest.json',m)
    for spec in m['jobs']:
        d=run/'jobs'/spec['id']; path=d/'result.json'
        if path.exists():continue
        if d.exists():
            # Preserve interrupted attempt evidence; fresh memory/trace for retry.
            archived=private_dir(run/'abandoned_attempts')/(spec['id']+'-'+uuid4().hex)
            d.rename(archived)
        private_dir(d)
        print('Running',spec['id'],flush=True)
        r=launch(run,d,spec,settings)
        write(path,r);report(run)
        time.sleep(1.1)
    if args.interruption: print(json.dumps(interruption(run,settings),indent=2))
    print(json.dumps(report(run),indent=2))

if __name__=='__main__':main()
