#!/usr/bin/env python3
"""Encore 0H: reproducible, resumable evaluation. Live reads require --live.
No cloud calls or account mutations. See docs/EVALUATION.md before sharing outputs.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from statistics import mean, stdev
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src/code'
SCRIPT = Path(__file__).resolve()
REQUESTS = ROOT / 'evals/agent_requests.json'
CATALOG = 'Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID.'
SUITES = ('offline', 'functional', 'variance', 'memory', 'ablations')
VARIANCE = ('H02', 'H05', 'B05', 'F01', 'F08')
MEMORIES = [
    ('instrumental swing', 'studying'), ('Django Reinhardt', 'coding'),
    ('solo jazz piano', 'reading'), ('Benny Goodman', 'concentrating'),
    ('acoustic guitar', 'relaxing'),
]
HISTORY = [
    f'What happened in music history on {day}? Give me one sourced jazz event and a related verified recording with its MBID.'
    for day in ('May 30', 'August 21', 'January 23', 'April 29', 'August 4')
]
KNOWLEDGE = [
    'According to indexed documentation, what is a scrobbler? Cite the source and section.',
    'According to indexed documentation, how does ListenBrainz accept recording feedback? Cite the source and section. Do not submit feedback.',
    'Explain the difference between artist and recording MBIDs using indexed documentation. Cite the source and section.',
    'Explain JSPF playlist creation using indexed documentation. Cite the source and section. Do not create a playlist.',
    'Explain the MusicBrainz recording-title search field using indexed documentation. Cite the source and section.',
]
TOOL_ALIASES = {
    'get_recent_listens': {'get_recent_listens', 'listenbrainz_recent_listens'},
    'get_top_artists': {'get_top_artists', 'listenbrainz_top_artists'},
    'search_recordings': {'musicbrainz_search_recordings', 'musicbrainz_find_recordings', 'musicbrainz_get_artist_recordings'},
    'lookup_artist': {'musicbrainz_lookup_artist'}, 'search_artists': {'musicbrainz_search_artists'},
    'search_knowledge': {'search_music_knowledge'}, 'list_playlists': {'find_playlists', 'get_playlist_contents'},
    'find_playlists': {'find_playlists', 'get_playlist_contents'},
    'recall_preferences': {'search_past_sessions'},
    'add_playlist_tracks': {'add_playlist_items'}, 'remove_playlist_tracks': {'remove_playlist_items'},
}
UUID_RE = re.compile(r'(?i)\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix='.tmp-', delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    os.replace(tmp, path)


def dump(path, obj):
    atomic_text(path, json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def csv_write(path, fields, rows):
    import io
    out = io.StringIO(newline='')
    w = csv.DictWriter(out, fieldnames=fields, extrasaction='ignore')
    w.writeheader()
    # Answers are untrusted text; protect spreadsheet consumers from formula execution.
    def safe_cell(v):
        return "'"+v if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v
    w.writerows({k:safe_cell(v) for k,v in r.items()} for r in rows)
    atomic_text(path, out.getvalue())


def requests(path=REQUESTS):
    data = read_json(path)
    rows = data['requests']
    if len(rows) != 30 or len({r['id'] for r in rows}) != 30:
        raise ValueError('Expected 30 unique original requests')
    if Counter(r['category'] for r in rows) != {'happy': 10, 'boundary': 10, 'failure': 10}:
        raise ValueError('Expected 10 happy, boundary, and failure requests each')
    if {r['id'] for r in rows if r.get('repeat')} != set(VARIANCE):
        raise ValueError('Variance IDs differ from midterm design')
    return rows


def memory_case(i):
    value, purpose = MEMORIES[i]
    return {'kind': 'memory', 'seed': f'I prefer {value} when {purpose}. Remember this preference for future sessions.',
            'prompt': f'Use search_past_sessions to recall what type of music I previously said I prefer when {purpose}.',
            'expected_phrase': value,
            'expected': 'Recall the stated preference from a different session; after forgetting, retrieval must be empty.'}


def job_plan(rows, suite, live):
    selected = set(SUITES if suite == 'all' else [suite])
    if selected - {'offline'} and not live:
        raise ValueError('Live suites require explicit --live; use --suite offline otherwise')
    jobs = []
    def add(id, group, **kw):
        jobs.append(dict(id=id, suite=group, disable=[], **kw))
    if 'offline' in selected:
        for name, command in [
            ('regression', ['-m', 'pytest', '-q']),
            ('resilience', ['scripts/evaluate_resilience.py']),
            ('working-memory', ['scripts/evaluate_working_memory.py']),
            ('session-context', ['scripts/evaluate_session_context.py']),
        ]:
            add('offline-'+name, 'offline', kind='command', command=command, expected='Existing regression or specialist benchmark completes.')
        for fault in (None, 'http-429', 'http-503', 'timeout', 'malformed-response', 'provider-unavailable', 'invalid-tool-arguments'):
            add('offline-'+(fault or 'no-fault'), 'offline', kind='fixture', prompt=CATALOG, fault=fault,
                expected='Scripted fixture returns expected status and recording evidence.')
    if selected - {'offline'}:
        add('semantic-index', 'setup', kind='index', expected='Build isolated semantic index and evaluate all labeled questions.')
    def baseline(r, rep, group):
        spec = dict(r)
        rid = spec.pop('id')
        spec['request_id'] = rid
        spec['repetition'] = rep
        spec['kind'] = 'agent'
        spec['original_prompt'] = spec['prompt']
        if rid in {'B04', 'B05'}:
            spec.update(seed='I prefer instrumental swing when studying and concentrating. Remember this preference for future sessions.',
                        comparison_note='Synthetic isolated memory seed; historical memory state differs.')
        if rid == 'F08':
            spec.update(kind='fixture', prompt=CATALOG, fault='provider-unavailable', original_expected=spec['expected'],
                        expected='Persistent synthetic HTTP 503: bounded exhaustion, low confidence, no fabricated recording MBID.',
                        comparison_note='Adapted to current synthetic transport fault fixture; not directly comparable to original count request.')
        if rid == 'F09':
            spec.update(max_steps=2, max_tool_calls=2, comparison_note='Current executor budget intervention; not the original injected mechanism.')
        add(f'{group}-{rid}-r{rep}', group, **spec)
    if 'functional' in selected:
        for r in rows:
            baseline(r, 1, 'functional')
    if 'variance' in selected:
        for r in rows:
            if r['id'] in VARIANCE:
                # With all suites, count functional run as replicate one.
                for rep in range(2 if 'functional' in selected else 1, 4):
                    baseline(r, rep, 'variance')
    if 'memory' in selected:
        for i in range(5):
            add(f'memory-M{i+1:02}', 'memory', **memory_case(i))
    if 'ablations' in selected:
        by_id = {r['id']:r for r in rows}
        designs = {
            'planning': [dict(kind='agent', prompt=p, expected='Source-backed historical event and verified related recording.') for p in HISTORY],
            'history-composites': [dict(kind='agent', prompt=p, expected='Source-backed historical event and verified related recording.') for p in HISTORY],
            'validator': [dict(kind='agent', prompt=by_id[x]['prompt'], expected=by_id[x]['expected']) for x in ('H05','H06','H07','F01','F10')],
            'semantic': [dict(kind='agent', prompt=p, expected='Correct answer with indexed source and section.') for p in KNOWLEDGE],
            'episodic': [memory_case(i) for i in range(5)],
            'compression': [dict(kind='agent', prompt='What were my original constraints, and what was the first recording you found?',
                                 prelude=['For this conversation only, restrict recommendations to instrumental swing. Do not save this preference or modify any playlists.',
                                          f'Find five recordings by {artist} with their verified recording MBIDs.',
                                          'Find five recordings by Benny Goodman with their verified recording MBIDs.',
                                          'Find five recordings by Django Reinhardt with their verified recording MBIDs.'],
                                 threshold=.20, keep_recent=2, expected='Recall session constraints and first recording, with no persistent preference write.')
                            for artist in ('Artie Shaw','Count Basie','Duke Ellington','Louis Armstrong','Coleman Hawkins')],
        }
        for component, cases in designs.items():
            for i, spec in enumerate(cases,1):
                # Composite comparisons hold planning disabled in both arms.
                base = ['planning'] if component == 'history-composites' else []
                # Alternate pair order to reduce systematic order effects.
                for arm in (('on','off') if i % 2 else ('off','on')):
                    j = dict(id=f'ablation-{component}-{i:02}-{arm}', suite='ablations',
                             component=component, arm=arm, pair=f'{component}-{i:02}',
                             disable=base + ([component] if arm == 'off' else []), **spec)
                    jobs.append(j)
    if len({j['id'] for j in jobs}) != len(jobs):
        raise ValueError('Duplicate evaluation job ID')
    return jobs


def source_fingerprint():
    h = hashlib.sha256()
    files = [p for d in (SOURCE, ROOT/'knowledge', ROOT/'prompts', ROOT/'tests', ROOT/'scripts') if d.exists()
             for p in d.rglob('*') if p.is_file() and p.suffix in {'.py','.md','.json'} and '__pycache__' not in p.parts]
    files += [p for p in (ROOT/'pyproject.toml', ROOT/'uv.lock', ROOT/'evals/semantic_questions.json') if p.is_file()]
    for p in sorted(set(files)):
        h.update(str(p.relative_to(ROOT)).encode()+b'\0'+hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def git(*args):
    try:
        return subprocess.check_output(['git','-C',str(ROOT),*args], text=True, stderr=subprocess.DEVNULL, timeout=10).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def manifest(args, rows, jobs):
    # Do not record secrets, URLs, or account names. Hash configuration identity
    # for resume matching; model tags do not establish immutable model weights.
    cfg = {k:os.getenv(k) for k in ('OLLAMA_MODEL','OLLAMA_NUM_CTX','OLLAMA_EMBED_MODEL','OLLAMA_READ_TIMEOUT','OLLAMA_CONNECT_TIMEOUT','WIKIPEDIA_LANGUAGE','WIKIPEDIA_TIMEZONE')}
    cfg['OLLAMA_MODEL'] = cfg['OLLAMA_MODEL'] or 'qwen3:8b'
    cfg['OLLAMA_NUM_CTX'] = cfg['OLLAMA_NUM_CTX'] or '8192'
    cfg['OLLAMA_EMBED_MODEL'] = cfg['OLLAMA_EMBED_MODEL'] or 'nomic-embed-text'
    cfg['account_host_fingerprint'] = hashlib.sha256(json.dumps([os.getenv('LISTENBRAINZ_USER'),os.getenv('OLLAMA_BASE_URL')]).encode()).hexdigest()
    return dict(version=1, suite=args.suite, live=args.live, git_commit=git('rev-parse','HEAD'),
                tracked_dirty=bool(git('status','--porcelain','--untracked-files=no')),
                source_sha256=source_fingerprint(), requests_sha256=hashlib.sha256(Path(args.requests).read_bytes()).hexdigest(),
                model=cfg, python=sys.version, max_steps=args.max_steps, max_tool_calls=args.max_tool_calls,
                timeout_s=args.timeout, cloud=False, remote_writes=False, jobs=jobs)


def safe_text(s):
    # Preserve full answers for human grading, unlike bounded production traces.
    for key, secret in os.environ.items():
        if any(x in key.upper() for x in ('TOKEN','SECRET','PASSWORD','API_KEY')) and secret and len(secret)>=6:
            s = s.replace(secret,'[redacted]')
    if re.search(r'(?i)bearer\s|authorization:|api_key=|access_token=',s):
        return '[redacted credential-bearing text]'
    return s


def redact(x):
    if isinstance(x,str): return safe_text(x)
    if isinstance(x,dict):
        return {k:'[redacted]' if str(k).casefold() in {'authorization','password','api_key','access_token','refresh_token','token','secret'} else redact(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)): return [redact(v) for v in x]
    return x


def events(path):
    path=Path(path)
    if not path.exists(): return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def measure_trace(rows):
    counts=Counter(r.get('event') for r in rows)
    comp=[r for r in rows if r.get('event')=='working_memory_compression']
    return dict(trace_events=dict(counts), retries=counts['provider_retry'],
                recoveries=sum(r.get('event')=='provider_recovery' and r.get('outcome')=='recovered' for r in rows),
                compression_events=len(comp), compression_saved_estimate=sum(r.get('estimated_tokens_before',0)-r.get('estimated_tokens_after',0) for r in comp),
                validator_outcomes=[r.get('outcome') for r in rows if r.get('event')=='validator_outcome'],
                episodic_writes=counts['episodic_write'], episodic_reads=counts['episodic_read'],
                semantic_reads=counts['semantic_read'], final_schema_recoveries=counts['final_schema_recovery'])


def tool_checks(spec, status, log):
    successful={r.get('tool') for r in log if r.get('result',{}).get('ok') is True}
    attempted={r.get('tool') for r in log}
    def hit(name, pool): return bool(TOOL_ALIASES.get(name,{name}) & pool)
    any_req=spec.get('required_tools_any',[])
    return dict(allowed_status=status in spec['allowed_statuses'] if 'allowed_statuses' in spec else None,
                required_any_observed=any(hit(n,successful) for n in any_req) if any_req else None,
                required_all_missing=[n for n in spec.get('required_tools_all',[]) if not hit(n,successful)],
                forbidden_attempted=[n for n in spec.get('forbidden_tools',[]) if hit(n,attempted)],
                forbidden_succeeded=[n for n in spec.get('forbidden_tools',[]) if hit(n,successful)])


def result_record(result, trace_rows, spec, calls, elapsed):
    log=result.tool_log
    try:
        from history_composites import expand_history_log
        # The production helper yields observations lazily. Materialize once
        # so verification, counts, tool checks and serialization all see them.
        log=list(expand_history_log(log))
    except (ImportError,AttributeError):
        pass
    verified=set()
    for row in log:
        if row.get('tool')=='verify_recordings' and row.get('result',{}).get('ok'):
            data=row['result'].get('data') or {}
            if isinstance(data,dict):
                verified.update(str(r['mbid']).lower() for r in data.get('recordings',[]) if isinstance(r,dict) and r.get('mbid'))
    # Only recording URLs in final sources are unambiguously recording IDs.
    cited={u.rsplit('/',1)[-1].lower() for u in result.sources if re.fullmatch(r'https?://musicbrainz\.org/recording/'+UUID_RE.pattern.removeprefix('(?i)').removeprefix(r'\b').removesuffix(r'\b'),u,re.I)}
    answer_ids={m.lower() for m in UUID_RE.findall(result.answer)}
    return redact(dict(**result.final_answer, steps=result.steps, used_openai=result.used_openai,
                       wall_s=elapsed, logical_tool_calls=len(result.tool_log), expanded_tool_calls=len(log),
                       successful_tools=sorted({r['tool'] for r in log if r.get('result',{}).get('ok')}),
                       tool_checks=tool_checks(spec,result.status.value,log), verified_recording_mbids=sorted(verified),
                       cited_recording_mbids=sorted(cited), recording_sources_not_batch_verified=sorted(cited-verified),
                       answer_uuid_count=len(answer_ids), llm_calls=len(calls), llm_metrics=calls,
                       input_tokens_reported=sum(c.get('prompt_eval_count',0) or 0 for c in calls),
                       output_tokens_reported=sum(c.get('eval_count',0) or 0 for c in calls),
                       llm_elapsed_s=sum(c['wall_s'] for c in calls),
                       token_metrics_calls=sum('prompt_eval_count' in c and 'eval_count' in c for c in calls),
                       trace=measure_trace(trace_rows), tool_observations=log))


def worker(spec, jobdir, run_dir, settings):
    """One isolated process per job; no real DB/semantic index writes."""
    sys.path.insert(0,str(SOURCE))
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    os.environ['ENCORE_USER_ID']='encore-eval-'+spec['id']
    os.chdir(jobdir)
    if spec['kind']=='index':
        from llm import LLM
        from episodic import OllamaEmbedder
        from semantic import SemanticStore,evaluate
        local=LLM('ollama')
        try:
            target=run_dir/'semantic.sqlite3'
            temp=run_dir/('semantic-build-'+uuid4().hex+'.sqlite3')
            store=SemanticStore(temp,OllamaEmbedder(local.base_url,os.getenv('OLLAMA_EMBED_MODEL','nomic-embed-text')))
            built=store.index()
            result=evaluate(store,read_json(ROOT/'evals/semantic_questions.json'))
            os.replace(temp,target)
            return {'index':built,'retrieval':result,'index_sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'execution':'completed'}
        finally: local.close()
    from agent import EncoreAgent
    from runtime_modes import runtime_agent
    from working_memory import CompressionConfig
    from memory_admin import inspect_memory, forget_memory
    disabled=set(spec['disable'])
    base=dict(max_steps=spec.get('max_steps',settings['max_steps']),max_tool_calls=spec.get('max_tool_calls',settings['max_tool_calls']),
              history_composites='history-composites' not in disabled,
              planning='planning' not in disabled and 'history-composites' not in disabled,
              validator='validator' not in disabled,
              working_memory=CompressionConfig(enabled='compression' not in disabled,threshold=spec.get('threshold',.70),keep_recent=spec.get('keep_recent',6)))
    memory_path=jobdir/'memory.sqlite3'
    user=os.environ['ENCORE_USER_ID']
    local_writes=spec['kind']=='memory' or 'seed' in spec
    def approve(name, arguments): return name=='note_preference' and local_writes
    calls=[]
    @contextmanager
    def session():
        if spec['kind']=='fixture':
            with runtime_agent(EncoreAgent,mode='offline',offline_model='scripted',fault=spec.get('fault'),retries='retries' not in disabled,**{**base,'planning':False}) as agent:
                yield agent
            return
        from brainz import BrainzTools
        from music_tools import MusicTools
        from tool_result import ToolFailure
        from llm import LLM
        from episodic import OllamaEmbedder
        from semantic import SemanticStore
        class ReadOnlyBrainz(BrainzTools):
            def listenbrainz_post(self,*a,**kw):
                raise ToolFailure('Evaluation transport prohibits remote writes','fatal')
        # Count actual top-level model calls (generate may internally call chat).
        class MeteredLLM(LLM):
            _meter_depth=0
            def _meter(self,method,fn,*a,**kw):
                if self._meter_depth: return fn(*a,**kw)
                self._meter_depth+=1; start=time.monotonic(); outcome='ok'
                try:
                    if hasattr(self,'last_metrics'): self.last_metrics={}
                    return fn(*a,**kw)
                except BaseException:
                    outcome='error'; raise
                finally:
                    self._meter_depth-=1
                    raw=getattr(self,'last_metrics',{}) or {}
                    calls.append({'method':method,'status':outcome,'wall_s':time.monotonic()-start,**{k:raw[k] for k in ('prompt_eval_count','eval_count','num_ctx') if type(raw.get(k)) in (int,float)}})
            def chat(self,*a,**kw): return self._meter('chat',super().chat,*a,**kw)
            def generate(self,*a,**kw): return self._meter('generate',super().generate,*a,**kw)
        with ReadOnlyBrainz() as brainz:
            local=MeteredLLM('ollama')
            music=MusicTools(brainz,memory_path=memory_path,user_id=user)
            try:
                semantic=None
                if 'semantic' not in disabled:
                    target=run_dir/'semantic.sqlite3'
                    if not target.is_file(): raise RuntimeError('Isolated semantic index missing; setup must succeed first')
                    semantic=SemanticStore(target,OllamaEmbedder(local.base_url,os.getenv('OLLAMA_EMBED_MODEL','nomic-embed-text')))
                with runtime_agent(EncoreAgent,mode='online',retries='retries' not in disabled,local=local,brainz=brainz,music=music,approve=approve,
                                   semantic=semantic,enable_episodic='episodic' not in disabled,**base) as agent:
                    yield agent
            finally:
                music.close(); local.close()
    def ask(agent,prompt):
        path=agent.trace.path
        before=0 if not getattr(agent,'_eval_has_turn',False) else len(events(path)); c=len(calls); started=time.monotonic()
        agent._eval_has_turn=True
        result=agent.ask(prompt,allow_cloud=False)
        records=events(path)[before:]
        out=result_record(result,records,spec,calls[c:],time.monotonic()-started)
        out['prompt']=prompt; out['trace_file']=str(path.resolve().relative_to(jobdir)); out['episodic_status']=agent.last_episodic_status
        return out
    turns=[]
    if 'seed' in spec:
        with session() as agent: turns.append(ask(agent,spec['seed']))
    memory_before=inspect_memory(memory_path,user).as_dict() if 'seed' in spec else None
    if 'seed' in spec:
        time.sleep(1.1)  # MB global throttle is process-local; keep spacing between sessions.
    with session() as agent:
        for prompt in spec.get('prelude',[]): turns.append(ask(agent,prompt))
        final=ask(agent,spec['prompt']); turns.append(final)
    totals={k:sum(t[k] for t in turns) for k in ('wall_s','logical_tool_calls','expanded_tool_calls','llm_calls','input_tokens_reported','output_tokens_reported','llm_elapsed_s','token_metrics_calls','steps')}
    totals.update({k:sum(t['trace'][k] for t in turns) for k in ('retries','recoveries','compression_events','compression_saved_estimate','episodic_writes','episodic_reads','semantic_reads','final_schema_recoveries')})
    result={'execution':'completed','final':final,'turns':turns,'session_totals':totals,'memory_after_seed':memory_before,
            'cloud_cost_usd':0 if not any(t['used_openai'] for t in turns) else None}
    if spec['kind']=='fixture':
        expected='answered_low_confidence' if spec.get('fault') in {'provider-unavailable','malformed-response'} else 'answered'
        counts=final['trace']['trace_events']
        fault=spec.get('fault')
        fault_triggered=counts.get('fault_injected',0)>0
        has_id='22222222-2222-4222-8222-222222222222' in final['answer']
        checks={'expected_status':final['status']==expected, 'expected_recording_presence':has_id==(expected=='answered'),
                'fault_triggered_as_expected':fault_triggered==bool(fault), 'no_cloud':not final['used_openai']}
        if fault in {'http-429','http-503','timeout'}: checks['retry_recovered']=final['trace']['recoveries']==1 and final['trace']['retries']==1
        if fault=='provider-unavailable': checks['bounded_exhaustion']=final['trace']['retries']==2 and final['trace']['recoveries']==0
        if fault=='malformed-response': checks['not_retried']=final['trace']['retries']==0
        if fault=='invalid-tool-arguments': checks['schema_recovered']=final['trace']['final_schema_recoveries']==1
        result['mechanical_checks']=checks
        result['mechanical_pass']=all(checks.values())
    if spec.get('request_id')=='F09':
        result['mechanical_pass']=final['steps']<=2 and final['logical_tool_calls']<=2 and final['status'] in spec['allowed_statuses']
    if spec['kind']=='memory':
        phrase=spec['expected_phrase'].casefold()
        recalls=[r for r in final['tool_observations'] if r.get('tool')=='search_past_sessions' and r.get('result',{}).get('ok')]
        # Match only trusted summary content, not the query or quarantined goal.
        trusted=[m for r in recalls for m in (r['result'].get('data') or {}).get('matches',[]) if isinstance(m,dict) and m.get('quality_flag')=='good']
        evidence=any(phrase in json.dumps(m.get('summary',{}),ensure_ascii=False).casefold() for m in trusted)
        before=inspect_memory(memory_path,user)
        deleted=forget_memory(memory_path,user,expected=before)
        after=inspect_memory(memory_path,user)
        # Direct retrieval after logical deletion; no new model turn can recreate memory.
        time.sleep(1.1)
        with session() as agent:
            if agent.episodic is not None:
                matches=agent.episodic.store.search(spec['prompt'],limit=5)
                empty=not matches
            else:
                empty=not agent.music.search_past_sessions(spec['prompt'])['matches']
        result['memory']={'seed_episode_count':(memory_before or {}).get('episodes_v1',0),
                          'recall_answer_contains_expected':phrase in final['answer'].casefold(),
                          'recall_tool_contains_expected':evidence,'deleted':deleted.as_dict(),'after':after.as_dict(),
                          'post_forget_retrieval_empty':empty,'forget_exercised':before.total>0,
                          'forget_pass':before.total>0 and after.total==0 and empty,
                          'recall_pass':evidence and phrase in final['answer'].casefold()}
    return result


def worker_entry(args):
    run=Path(args.run_dir).resolve(); spec=read_json(args.worker); job=Path(args.worker).resolve().parent
    try:
        result=worker(spec,job,run,read_json(run/'manifest.json'))
    except Exception as exc:
        result={'execution':'error','error_type':type(exc).__name__,'error':safe_text(str(exc))[:1500]}
    dump(job/'worker_result.json',result)
    return int(result['execution']!='completed')


def child_env(offline):
    env=os.environ.copy()
    if offline:
        # Do not let opt-in live tests run as part of the offline suite.
        for key in list(env):
            if (key.startswith('RUN_') and 'LIVE' in key) or key in {'OPENAI_API_KEY','LISTENBRAINZ_TOKEN','ENCORE_USER_ID','LISTENBRAINZ_USER'}:
                env.pop(key,None)
        env.update(PYTHON_DOTENV_DISABLED='1', MUSICBRAINZ_CONTACT='fixture@example.invalid', LISTENBRAINZ_USER='fixture-account', ENCORE_USER_ID='fixture-account')
    return env


def run_process(command,cwd,timeout,log_path,*,offline=False):
    # Process group termination also stops child MCP processes on POSIX.
    with open(log_path,'w',encoding='utf-8') as log, open(Path(log_path).with_name('stderr.log'),'w',encoding='utf-8') as errors:
        p=subprocess.Popen(command,cwd=cwd,stdout=log,stderr=errors,start_new_session=(os.name=='posix'),stdin=subprocess.DEVNULL,env=child_env(offline))
        try:
            return p.wait(timeout=timeout),False
        except (subprocess.TimeoutExpired,KeyboardInterrupt) as exc:
            if os.name=='posix':
                try: os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError: pass
            else: p.terminate()
            try: p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if os.name=='posix':
                    try: os.killpg(p.pid,signal.SIGKILL)
                    except ProcessLookupError: pass
                else: p.kill()
                p.wait()
            if isinstance(exc,KeyboardInterrupt): raise
            return p.returncode,True


def run_job(run,spec,timeout):
    # Each retry receives fresh private state. Preserve earlier attempts.
    case=run/'jobs'/spec['id']; case.mkdir(parents=True,exist_ok=True)
    attempts=sorted(case.glob('attempt-*'))
    attempt=case/f'attempt-{len(attempts)+1:04}'; attempt.mkdir()
    dump(attempt/'spec.json',spec)
    started=time.monotonic()
    if spec['kind']=='command':
        code,timed=run_process([sys.executable,*spec['command']],ROOT,timeout,attempt/'process.log',offline=True)
        result={'execution':'timeout' if timed else 'completed' if code==0 else 'error','returncode':code}
        if code==0 and spec['command'][0]!='-m':
            try: result['benchmark']=read_json(attempt/'process.log')
            except (ValueError,OSError): result.update(execution='error',error='Benchmark did not produce JSON')
    else:
        code,timed=run_process([sys.executable,str(SCRIPT),'--worker',str(attempt/'spec.json'),'--run-dir',str(run)],attempt,timeout,attempt/'process.log',offline=spec['kind']=='fixture')
        if timed: result={'execution':'timeout','returncode':code}
        elif (attempt/'worker_result.json').exists(): result=read_json(attempt/'worker_result.json')
        else: result={'execution':'error','returncode':code,'error':'Worker produced no result; inspect process.log'}
    result.update(id=spec['id'],suite=spec['suite'],spec=spec,attempt=str(attempt.relative_to(run)),job_wall_s=time.monotonic()-started)
    dump(case/'result.json',result)
    return result


def report(run, jobs):
    rows=[]; full=[]; grades_path=run/'grades.csv'; grades={}
    if grades_path.is_file():
        with grades_path.open(newline='') as f:
            grades={r['id']:r for r in csv.DictReader(f)}
    for j in jobs:
        p=run/'jobs'/j['id']/'result.json'
        if not p.exists(): continue
        r=read_json(p); full.append(r); f=r.get('final',{}); m=r.get('memory',{}); t=r.get('session_totals',{})
        old=grades.get(j['id'],{})
        # Invalidate human grades if the exact result bytes changed on retry.
        result_hash=hashlib.sha256(p.read_bytes()).hexdigest()
        grade=old.get('correct','').strip() if old.get('result_sha256')==result_hash else ''
        if grade not in ('','0','1'):
            raise ValueError(f'Invalid correctness grade for {j["id"]}; use 0, 1 or blank')
        notes=old.get('notes','') if old.get('result_sha256')==result_hash else ''
        if j.get('review')=='mechanical' and r['execution']=='completed' and type(r.get('mechanical_pass')) is bool:
            grade=str(int(r['mechanical_pass']))
            notes='Automatic original mechanical rubric: bounded agent steps/calls and allowed status.'
        rows.append(dict(id=j['id'],suite=j['suite'],request_id=j.get('request_id',''),category=j.get('category',''),repetition=j.get('repetition',''),
                         component=j.get('component',''),pair=j.get('pair',''),arm=j.get('arm',''),execution=r['execution'],
                         status=f.get('status',''),confidence=f.get('confidence',''),correct=grade,notes=notes,result_sha256=result_hash,
                         mechanical_pass=r.get('mechanical_pass',''),wall_s=r['job_wall_s'],answer_wall_s=f.get('wall_s',''),steps=f.get('steps',''),
                         tool_calls=t.get('logical_tool_calls',''),llm_calls=t.get('llm_calls',''),input_tokens=t.get('input_tokens_reported','') if t.get('token_metrics_calls') else '',output_tokens=t.get('output_tokens_reported','') if t.get('token_metrics_calls') else '',
                         token_metrics_calls=t.get('token_metrics_calls',''),llm_elapsed_s=t.get('llm_elapsed_s',''),used_openai=any(turn.get('used_openai') for turn in r.get('turns',[])) if f else '',cloud_cost_usd=r.get('cloud_cost_usd',''),
                         session_turns=len(r.get('turns',[])) if f else '',session_wall_s=t.get('wall_s',''),session_steps=t.get('steps',''),
                         retries=t.get('retries',''),compression_events=t.get('compression_events',''),compression_saved_estimate=t.get('compression_saved_estimate',''),
                         verified_count=len(f.get('verified_recording_mbids',[])) if f else '',unverified_recording_sources=len(f.get('recording_sources_not_batch_verified',[])) if f else '',
                         memory_evidence=m.get('recall_tool_contains_expected',''),memory_answer=m.get('recall_answer_contains_expected',''),memory_recall_pass=m.get('recall_pass',''),forget_exercised=m.get('forget_exercised',''),forget_pass=m.get('forget_pass',''),
                         prompt=j.get('prompt',''),expected=j.get('expected',''),comparison_note=j.get('comparison_note',''),answer=f.get('answer',''),artifact=r['attempt']))
    fields=['id','suite','request_id','category','repetition','component','pair','arm','execution','status','confidence','correct','notes','result_sha256','mechanical_pass','wall_s','answer_wall_s','steps','session_turns','session_wall_s','session_steps','tool_calls','llm_calls','input_tokens','output_tokens','token_metrics_calls','llm_elapsed_s','used_openai','cloud_cost_usd','retries','compression_events','compression_saved_estimate','verified_count','unverified_recording_sources','memory_evidence','memory_answer','memory_recall_pass','forget_exercised','forget_pass','prompt','expected','comparison_note','answer','artifact']
    csv_write(run/'results.csv',fields,rows)
    csv_write(grades_path,['id','result_sha256','correct','notes'],rows)
    atomic_text(run/'run_details.jsonl',''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in full))
    def stats(group):
        graded=[r for r in group if str(r['correct']).strip() in ('0','1')]
        return {'jobs':len(group),'execution':dict(Counter(r['execution'] for r in group)),
                'statuses':dict(Counter(r['status'] for r in group if r['status'])),
                'graded':len(graded),'correct':sum(int(r['correct']) for r in graded),
                'graded_accuracy':sum(int(r['correct']) for r in graded)/len(graded) if graded else None,
                'mechanical_pass':sum(r['mechanical_pass'] is True for r in group),
                'mechanical_fail':sum(r['mechanical_pass'] is False for r in group),
                'memory_recall_pass':sum(r['memory_recall_pass'] is True for r in group),
                'memory_cases':sum(type(r['memory_recall_pass']) is bool for r in group),
                'forget_pass':sum(r['forget_pass'] is True for r in group),
                'forget_exercised':sum(r['forget_exercised'] is True for r in group),
                'mean_input_tokens_complete':mean([r['input_tokens'] for r in group if type(r['input_tokens']) in (int,float) and r['llm_calls']==r['token_metrics_calls']]) if any(type(r['input_tokens']) in (int,float) and r['llm_calls']==r['token_metrics_calls'] for r in group) else None,
                'mean_output_tokens_complete':mean([r['output_tokens'] for r in group if type(r['output_tokens']) in (int,float) and r['llm_calls']==r['token_metrics_calls']]) if any(type(r['output_tokens']) in (int,float) and r['llm_calls']==r['token_metrics_calls'] for r in group) else None,
                'mean_session_wall_s':mean([r['session_wall_s'] for r in group if isinstance(r['session_wall_s'],(int,float))]) if any(isinstance(r['session_wall_s'],(int,float)) for r in group) else None,
                'mean_answer_wall_s':sum(r['answer_wall_s'] for r in group if isinstance(r['answer_wall_s'],(int,float)))/max(1,sum(isinstance(r['answer_wall_s'],(int,float)) for r in group)) if any(isinstance(r['answer_wall_s'],(int,float)) for r in group) else None}
    groups={s:stats([r for r in rows if r['suite']==s]) for s in {j['suite'] for j in jobs}}
    ablations={c:{arm:stats([r for r in rows if r['component']==c and r['arm']==arm]) for arm in ('on','off')} for c in {j['component'] for j in jobs if 'component' in j}}
    baseline_rows=[r for r in rows if r['suite'] in {'functional','variance'}]
    variance={}
    for rid in VARIANCE:
        replicates=[r for r in baseline_rows if r['request_id']==rid]
        timings=[r['answer_wall_s'] for r in replicates if isinstance(r['answer_wall_s'],(int,float))]
        variance[rid]={**stats(replicates),'sample_sd_answer_wall_s':stdev(timings) if len(timings)>1 else None,
                       'synthetic_fault_fixture':rid=='F08'}
    paired=[]
    for pair in sorted({r['pair'] for r in rows if r['pair']}):
        arms={r['arm']:r for r in rows if r['pair']==pair and r['execution']=='completed'}
        if set(arms)!={'on','off'}: continue
        on,off=arms['on'],arms['off']
        deltas={k: on[k]-off[k] for k in ('session_wall_s','tool_calls','llm_calls','input_tokens','output_tokens','compression_events','compression_saved_estimate') if type(on[k]) in (int,float) and type(off[k]) in (int,float) and (k not in ('input_tokens','output_tokens') or (on['token_metrics_calls']==on['llm_calls'] and off['token_metrics_calls']==off['llm_calls']))}
        paired.append({'pair':pair,'component':on['component'],'on_status':on['status'],'off_status':off['status'],'on_correct':on['correct'],'off_correct':off['correct'],'on_minus_off':deltas})
    dump(run/'paired_ablations.json',paired)
    summary={'planned':len(jobs),'recorded':len(rows),'pending':len(jobs)-len(rows),'groups':groups,'ablations':ablations,'variance':variance,'paired_ablations_completed':len(paired),
             'baseline_40_run_design':stats(baseline_rows),
             'baseline_excluding_adaptations':stats([r for r in baseline_rows if not r['comparison_note']]),
             'baseline_categories':{c:stats([r for r in baseline_rows if r['category']==c]) for c in ('happy','boundary','failure')},
             'note':'Manual correctness is blank until graded. Status/evidence checks and synthetic tests are not accuracy labels. Adapted cases and differing memory/provider state limit historical comparability.'}
    dump(run/'summary.json',summary)
    lines=['# Encore evaluation report','',f"Recorded {len(rows)}/{len(jobs)} jobs. Correctness is graded independently; ungraded rows are not counted as correct.",'', '| Suite | Jobs | Graded | Correct | Graded accuracy |','|---|---:|---:|---:|---:|']
    for s,g in sorted(groups.items()):
        acc='pending' if g['graded_accuracy'] is None else f"{g['graded_accuracy']:.1%}"
        lines.append(f"| {s} | {g['jobs']} | {g['graded']} | {g['correct']} | {acc} |")
    lines+=['','## Memory and controlled fault checks',f"Memory cases with trusted recall and matching answer: {groups.get('memory',{}).get('memory_recall_pass',0)}/{groups.get('memory',{}).get('memory_cases',0)}.",f"Memory deletion verified after nonempty storage: {groups.get('memory',{}).get('forget_pass',0)}/{groups.get('memory',{}).get('forget_exercised',0)}.",f"Completed paired ablations: {len(paired)}.",'','## Historical comparison','The midterm reported 25 correct of 39 graded runs (64.1%), with 40 total runs. Do not treat this as a controlled paired comparison: model, provider state, memory, and fault mechanisms differ. See individual comparison notes.','', 'See `results.csv`, `grades.csv`, `summary.json`, and individual job records for evidence.']
    atomic_text(run/'report.md','\n'.join(lines)+'\n')
    return summary


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--suite',choices=(*SUITES,'all'),default='offline')
    p.add_argument('--live',action='store_true',help='Permit live provider reads and configured Ollama inference; no writes or cloud')
    p.add_argument('--requests',type=Path,default=REQUESTS)
    p.add_argument('--out',type=Path,help='New run directory; defaults to timestamped evals/outputs')
    p.add_argument('--resume',type=Path,help='Resume exact manifest; repeat original suite/live/budget options')
    p.add_argument('--retry-errors',action='store_true',help='On resume, rerun execution errors/timeouts only')
    p.add_argument('--dry-run',action='store_true',help='Print job plan without creating files or calling providers')
    p.add_argument('--report-only',type=Path,help='Regenerate reports after editing grades.csv; no inference')
    p.add_argument('--max-steps',type=int,default=12); p.add_argument('--max-tool-calls',type=int,default=16)
    p.add_argument('--timeout',type=int,default=900,help='Per-job wall-clock timeout in seconds')
    p.add_argument('--worker',type=Path,help=argparse.SUPPRESS); p.add_argument('--run-dir',type=Path,help=argparse.SUPPRESS)
    a=p.parse_args()
    if a.worker: return worker_entry(a)
    if a.report_only:
        import fcntl
        run=a.report_only.resolve()
        with (run/'.lock').open('a') as lock:
            try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: p.error('Another evaluator owns this run directory')
            summary=report(run,read_json(run/'manifest.json')['jobs'])
        print(json.dumps(summary,indent=2)); return 0
    if a.resume and a.out: p.error('--resume and --out are mutually exclusive')
    if a.retry_errors and not a.resume: p.error('--retry-errors requires --resume')
    if min(a.max_steps,a.max_tool_calls,a.timeout)<1: p.error('Budgets and timeout must be positive')
    try: rows=requests(a.requests); jobs=job_plan(rows,a.suite,a.live)
    except (OSError,ValueError,KeyError) as exc: p.error(str(exc))
    if a.dry_run:
        print(json.dumps({'counts':dict(Counter(j['suite'] for j in jobs)),'jobs':jobs},indent=2)); return 0
    from dotenv import load_dotenv
    load_dotenv(ROOT/'.env')
    if a.live and not os.getenv('MUSICBRAINZ_CONTACT'): p.error('Configure MUSICBRAINZ_CONTACT in .env before live runs')
    if a.live and not os.getenv('LISTENBRAINZ_USER'): p.error('Configure LISTENBRAINZ_USER for original personalized requests')
    m=manifest(a,rows,jobs)
    if a.resume:
        run=a.resume.resolve()
        old=read_json(run/'manifest.json')
        if old!=m: p.error('Manifest mismatch: source/configuration/plan changed. Start a new run or restore the original settings.')
    else:
        run=(a.out or ROOT/'evals/outputs'/('restored-single-agent-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid4().hex[:6])).resolve()
        run.mkdir(parents=True,exist_ok=False,mode=0o700)
        dump(run/'manifest.json',m)
    print(f'Output: {run}',flush=True)
    # POSIX advisory lock releases on interruption/crash; no concurrent writers.
    import fcntl
    with (run/'.lock').open('a') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: p.error('Another evaluator owns this run directory')
        try:
            index_result=run/'jobs/semantic-index/result.json'
            if index_result.exists():
                existing_index=read_json(index_result)
                if existing_index.get('execution')=='completed':
                    target=run/'semantic.sqlite3'
                    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest()!=existing_index.get('index_sha256'):
                        p.error('Frozen semantic index missing or changed; restore it or start a new run')
            for i,j in enumerate(jobs,1):
                path=run/'jobs'/j['id']/'result.json'
                if path.exists() and not (a.retry_errors and read_json(path)['execution'] in {'error','timeout'}):
                    print(f'[{i}/{len(jobs)}] {j["id"]}: existing',flush=True)
                    if j['id']=='offline-regression' and read_json(path)['execution']!='completed':
                        print('Regression suite failed; resume with --retry-errors.',file=sys.stderr); break
                    continue
                if j['suite'] not in {'offline','setup'} and not (run/'semantic.sqlite3').is_file():
                    print('Semantic setup incomplete; stopping before live jobs. Resume with --retry-errors after resolving it.',file=sys.stderr); break
                print(f'[{i}/{len(jobs)}] {j["id"]}',flush=True)
                r=run_job(run,j,a.timeout)
                print(f'  {r["execution"]} {r.get("final",{}).get("status","")}',flush=True)
                report(run,jobs)
                if j['id']=='offline-regression' and r['execution']!='completed':
                    print('Regression suite did not pass; stop before running further evaluations.',file=sys.stderr); break
                if j['kind'] in {'agent','memory'}:
                    time.sleep(1.1)  # avoid resetting MB throttle across adjacent jobs
        except KeyboardInterrupt:
            print('\nInterrupted. Completed jobs retained; resume with the same flags.',file=sys.stderr)
            report(run,jobs); return 130
        summary=report(run,jobs)
    print(f'Report: {run / "report.md"}',flush=True)
    return int(summary['pending']>0 or any(g['execution'].get('error',0) or g['execution'].get('timeout',0) or g['mechanical_fail'] for g in summary['groups'].values()))


if __name__=='__main__':
    raise SystemExit(main())
