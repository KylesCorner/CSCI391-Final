#!/usr/bin/env python3
"""Run a reproducible, sequential Encore ablation without changing agent code."""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import time

GOLDENS = {
    'G1': ('What happened in music history on November 21? Give me two sourced events and related verified recordings.', 11, 21, 2),
    'G2': ('Find music-history events on January 23 involving jazz musicians and connect one to a MusicBrainz recording.', 1, 23, 1),
    'G3': ('Build an On This Day playlist based on my ListenBrainz tastes. Omit any event without a reliable date or recording match. Use December 4 as the historical calendar date.', 12, 4, 3),
}
CONFIGS = {
    'A': ['--disable', 'planning'],
    'B': ['--history-composites', '--planning', '--disable', 'planning'],
    'C': ['--history-composites', '--planning'],
}

def write_json(path, data):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    temp.replace(path)


def schedule(repeats, seed, configs, goldens):
    rng = random.Random(seed)
    result = []
    # Randomize each replicate block to reduce systematic temporal bias.
    for rep in range(1, repeats+1):
        block = [(g,c,rep) for g in goldens for c in configs]
        rng.shuffle(block)
        result.extend(block)
    return result


def command(root, golden, config, steps, calls):
    return [sys.executable, str(root/'src/code/agent.py'), '--local-only', '--debug', '--json',
            '--max-steps', str(steps), '--max-tool-calls', str(calls),
            *CONFIGS[config], GOLDENS[golden][0]]


def fingerprint(root):
    paths = sorted((root/'src/code').rglob('*.py'))
    paths += [p for p in (root/'pyproject.toml', root/'uv.lock') if p.is_file()]
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def git_metadata(root):
    try:
        commit = subprocess.check_output(['git','rev-parse','HEAD'], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=root,text=True,stderr=subprocess.DEVNULL).strip())
        return {'commit':commit,'tracked_dirty':dirty}
    except (OSError, subprocess.CalledProcessError):
        return {'commit':None,'tracked_dirty':None}


def run_one(root, out, g, c, rep, args):
    directory = out/f'{g}_{c}_{rep:02d}'
    directory.mkdir(exist_ok=False, mode=0o700)
    cmd = command(root,g,c,args.max_steps,args.max_tool_calls)
    trace_dir = root/'traces'
    before = set(trace_dir.glob('*.jsonl'))
    now = dt.datetime.now().astimezone()
    _, month, day, target = GOLDENS[g]
    # G3 fixes the date of the original live golden for comparability.
    metadata = dict(golden=g, config=c, repetition=rep, prompt=GOLDENS[g][0],
                    expected_month=month, expected_day=day, target_pairs=target,
                    started_at=now.isoformat(), command=cmd, max_steps=args.max_steps,
                    max_tool_calls=args.max_tool_calls, timeout_s=args.timeout,
                    fixed_date_variant=(g=='G3'),
                    state='running')
    write_json(directory/'run.json',metadata)
    started=time.monotonic()
    try:
        with (directory/'stdout.txt').open('wb') as stdout, (directory/'stderr.txt').open('wb') as stderr:
            try:
                p=subprocess.run(cmd,cwd=root,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,timeout=args.timeout,check=False)
                metadata.update(returncode=p.returncode,state='finished')
            except subprocess.TimeoutExpired:
                metadata.update(returncode=None,state='timeout')
            except OSError as exc:
                metadata.update(returncode=None,state='launch_error',error_type=type(exc).__name__)
    finally:
        metadata['wall_seconds']=round(time.monotonic()-started,6)
        new=sorted(set(trace_dir.glob('*.jsonl'))-before)
        metadata['trace_candidates']=[p.name for p in new]
        if len(new)==1:
            shutil.copy2(new[0],directory/'trace.jsonl')
        elif len(new)>1:
            # Do not attribute another concurrent Encore run to this experiment.
            metadata['trace_error']='ambiguous_new_traces'
        else:
            metadata['trace_error']='no_new_trace'
        write_json(directory/'run.json',metadata)
    return metadata


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--repeats',type=int,default=5)
    p.add_argument('--seed',type=int,default=391)
    p.add_argument('--configs',nargs='+',choices=CONFIGS,default=list(CONFIGS))
    p.add_argument('--goldens',nargs='+',choices=GOLDENS,default=list(GOLDENS))
    p.add_argument('--max-steps',type=int,default=25)
    p.add_argument('--max-tool-calls',type=int,default=35)
    p.add_argument('--timeout',type=float,default=300)
    p.add_argument('--delay',type=float,default=2)
    p.add_argument('--dry-run',action='store_true')
    args=p.parse_args()
    if min(args.repeats,args.max_steps,args.max_tool_calls,args.timeout)<=0 or args.delay<0: p.error('Invalid budgets')
    if len(set(args.configs))!=len(args.configs) or len(set(args.goldens))!=len(args.goldens): p.error('Duplicate configuration or golden')
    root=args.root.resolve(); out=args.output.resolve()
    if not (root/'src/code/agent.py').is_file(): p.error('Invalid Encore repository root')
    jobs=schedule(args.repeats,args.seed,args.configs,args.goldens)
    print(f'{len(jobs)} runs; output={out}',flush=True)
    if args.dry_run:
        for g,c,r in jobs: print(g,c,r,json.dumps(command(root,g,c,args.max_steps,args.max_tool_calls)))
        return
    os.umask(0o077)
    out.mkdir(parents=True,exist_ok=False,mode=0o700)
    manifest=dict(schema=1,created_at=dt.datetime.now().astimezone().isoformat(),python=sys.version,
                  seed=args.seed,repeats=args.repeats,configs=args.configs,goldens=args.goldens,
                  max_steps=args.max_steps,max_tool_calls=args.max_tool_calls,timeout_s=args.timeout,
                  delay_s=args.delay,source_sha256=fingerprint(root),git=git_metadata(root),
                  schedule=[dict(golden=g,config=c,repetition=r) for g,c,r in jobs])
    write_json(out/'manifest.json',manifest)
    for i,(g,c,r) in enumerate(jobs,1):
        print(f'[{i}/{len(jobs)}] {g} {c} repeat {r}',flush=True)
        m=run_one(root,out,g,c,r,args)
        print(f"  {m['state']}; rc={m['returncode']}; {m['wall_seconds']:.2f}s; traces={len(m['trace_candidates'])}",flush=True)
        if i<len(jobs): time.sleep(args.delay)
    print(f'Finished. Analyze with: {sys.executable} scripts/analyze_ablation.py {out}',flush=True)

if __name__=='__main__': main()
