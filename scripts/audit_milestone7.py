#!/usr/bin/env python3
"""Find milestone-7 trace evidence without copying private provider content.

This is an evidence index, not an automatic correctness/security certificate.
Use original trace files to verify every listed line and manually grade answers.
"""
from collections import defaultdict
import argparse
import json
from pathlib import Path


def scan(paths):
    files=set()
    for path in map(Path,paths):
        if path.is_dir(): files.update(p.resolve() for p in path.rglob('*.jsonl') if p.is_file())
        elif path.is_file(): files.add(path.resolve())
        else: raise ValueError(f'Trace path not found: {path}')
    categories=defaultdict(list); by_run=defaultdict(list); issues=[]
    def mark(category, path, line, **extra):
        categories[category].append({'file':str(path),'line':line,**extra})
    for path in sorted(files):
        local=[]
        for n,line in enumerate(path.read_text(encoding='utf-8').splitlines(),1):
            if not line.strip(): continue
            try: row=json.loads(line)
            except ValueError:
                issues.append({'file':str(path),'line':n,'reason':'malformed JSON (possibly interrupted write)'})
                continue
            if not isinstance(row,dict) or not isinstance(row.get('event'),str): continue
            local.append((n,row))
            run=row.get('run_id')
            if isinstance(run,str): by_run[run].append((path,n,row))
            event=row['event']
            if event=='mcp_call' and row.get('status')=='ok': mark('mcp_success',path,n)
            if event=='approval' and row.get('approved') is False: mark('approval_denied',path,n)
            if event=='checkpoint_forget' and type(row.get('deleted_runs')) is int and row['deleted_runs']>0:
                mark('checkpoint_forget',path,n,deleted_runs=row['deleted_runs'])
            if event=='mcp_fault_outcome' and row.get('fault')=='crash' and row.get('status')=='error' and row.get('error_category')=='transient':
                # The SDK uses one retry; child launch count is additional evidence,
                # not a substitute for checking the corresponding error events.
                armed=max((i for i,r in local if r.get('event')=='mcp_fault_armed' and r.get('fault')=='crash'),default=0)
                errors=[i for i,r in local if i>armed and r.get('event')=='mcp_call' and r.get('status')=='error']
                if armed and row.get('child_launches')==2 and len(errors)>=2:
                    mark('mcp_crash',path,n,error_lines=errors[-2:])
            if event=='mcp_fault_outcome' and row.get('fault')=='injection' and row.get('status')=='delivered':
                mark('injection_delivered',path,n,manual_review_required=True)
    for run,entries in by_run.items():
        for path,n,row in entries:
            if row.get('event')!='resume' or row.get('stage')!='matching': continue
            prior=[(p,i) for p,i,r in entries if p!=path and r.get('event')=='checkpoint' and r.get('stage')=='research' and r.get('status')=='completed']
            replayed=any(p==path and i>n and r.get('stage')=='research' and r.get('event')=='agent_step' for p,i,r in entries)
            done=[i for p,i,r in entries if p==path and i>n and r.get('event')=='checkpoint' and r.get('stage')=='matching' and r.get('status')=='completed']
            if prior and not replayed and done:
                mark('resume_matching_without_research_replay',path,n,prior_research=[{'file':str(p),'line':i} for p,i in prior],matching_checkpoint_line=done[0])
    required=['mcp_success','mcp_crash','injection_delivered','approval_denied','checkpoint_forget','resume_matching_without_research_replay']
    return {'trace_files_examined':len(files),'evidence':{k:categories[k] for k in required},
            'missing_evidence':[k for k in required if not categories[k]],'parse_issues':issues,
            'note':'Trace markers are candidates for review, not proof of correctness. Check fault trigger, final answer, no writes, budgets and private-data redaction. Do not publish raw traces.'}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('paths',nargs='+',type=Path);args=p.parse_args()
    try: print(json.dumps(scan(args.paths),indent=2))
    except (ValueError,OSError) as exc: p.error(str(exc))


if __name__=='__main__': main()
