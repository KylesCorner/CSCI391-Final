#!/usr/bin/env python3
"""Extract trace-backed metrics, preserving missing measurements and failed runs."""
from __future__ import annotations
import argparse
import ast
import csv
import json
from pathlib import Path
import statistics


def last(events, name):
    return next((e for e in reversed(events) if e.get('event')==name), {})


def logs_metrics(path):
    rows=[]
    if not path.exists(): return rows
    for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
        if not line.startswith('Ollama inference: '): continue
        try: value=ast.literal_eval(line.partition(': ')[2])
        except (SyntaxError,ValueError): continue
        if isinstance(value,dict): rows.append(value)
    return rows


def sum_field(rows, key):
    if not rows: return None
    if any(type(r.get(key)) not in (int,float) for r in rows): return None
    return sum(r[key] for r in rows)


def read_trace(path):
    if not path.exists(): return [], 'missing_trace'
    try:
        rows=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
        if not rows or any(not isinstance(r,dict) for r in rows): return [],'invalid_trace'
        if len({r.get('run_id') for r in rows})!=1 or not rows[0].get('run_id'): return [],'mixed_run_ids'
        return rows,None
    except (ValueError,OSError): return [],'invalid_trace'


def measure(directory):
    m=json.loads((directory/'run.json').read_text())
    e,error=read_trace(directory/'trace.jsonl')
    final=last(e,'final'); turn=last(e,'turn_result'); history=last(e,'history_evidence'); comp=last(e,'history_composite_metrics'); prefs=last(e,'history_personalization'); plan=last(e,'plan_complete'); workflow=last(e,'history_workflow'); config=last(e,'plan_config')
    logs=logs_metrics(directory/'stderr.txt')
    exec_rows=[x for x in e if x.get('event')=='ollama_metrics']
    planner_calls=sum(x.get('event')=='plan_attempt' and x.get('status')=='started' for x in e)
    execution_calls=comp.get('actual_model_calls',len(exec_rows)) if e else None
    total_calls=planner_calls+execution_calls if execution_calls is not None else None
    # Debug logs include initial planner inference; trace metrics alone do not.
    coverage=(len(logs)==total_calls) if total_calls is not None and total_calls>0 else None
    # Do not guess token totals when a provider error or missing log hides metrics.
    full_logs=logs if coverage else []
    tools=[x for x in e if x.get('event')=='tool_call' and x.get('tool')!='final_answer' and not x.get('cache_hit')]
    batch=any(x.get('tool')=='verify_recordings' for x in tools)
    primitive=comp.get('primitive_reads') if comp else (len(tools) if final and not batch else None)
    date_ok=(history.get('month'),history.get('day'))==(m['expected_month'],m['expected_day'])
    pairs=history.get('matched_recordings')
    plan_ok=(plan.get('complete') is True) if m['config']=='C' else True
    config_ok=(config.get('enabled')==(m['config']=='C'))
    evidence_ok=(type(pairs) is int and pairs>=m['target_pairs'] and date_ok and history.get('source_count',0)>=2 and (m['golden']!='G3' or (prefs.get('status')=='available' and prefs.get('matched_artists',0)>=m['target_pairs'])))
    success=bool(not error and m.get('returncode')==0 and m.get('state')=='finished' and turn.get('status')=='answered' and config_ok and plan_ok and evidence_ok)
    return dict(golden=m['golden'],config=m['config'],repetition=m['repetition'],success=success,
                process_state=m.get('state'),returncode=m.get('returncode'),trace_error=error or m.get('trace_error'),run_id=e[0].get('run_id') if e else None,
                model=last(e,'tools_available').get('model'),status=turn.get('status'),confidence=turn.get('confidence'),config_verified=config_ok,date_verified=date_ok,
                verified_events=history.get('verified_events'),verified_pairs=pairs,matched_preference_artists=prefs.get('matched_artists'),source_count=history.get('source_count'),
                steps=comp.get('agent_steps',final.get('step')),logical_tool_calls=comp.get('logical_tool_calls',final.get('tool_calls')),
                primitive_reads=primitive,batch_read_count_unknown=batch and not comp,execution_llm_calls=execution_calls,planner_llm_calls=planner_calls if e else None,total_llm_calls=total_calls,
                debug_metric_count=len(logs),metric_coverage=coverage,prompt_tokens=sum_field(full_logs,'prompt_eval_count'),completion_tokens=sum_field(full_logs,'eval_count'),
                inference_seconds=sum_field(full_logs,'elapsed_s'),execution_prompt_tokens=sum_field(exec_rows,'prompt_eval_count'),
                planner_prompt_tokens=(sum_field(logs[:planner_calls],'prompt_eval_count') if planner_calls and coverage else (0 if e and not planner_calls else None)),
                wall_seconds=m.get('wall_seconds'),trace_seconds=round(e[-1]['timestamp']-e[0]['timestamp'],6) if e and all(type(x.get('timestamp')) in (int,float) for x in (e[0],e[-1])) else None,
                revisions=plan.get('revisions',sum(x.get('event')=='plan_revision' for x in e)) if e else None,
                plan_complete=plan.get('complete'),recovery=workflow.get('recovery'),budget_exhausted=(turn.get('status')=='budget_exceeded' or comp.get('reserved_finalization') is True) if turn else None,
                trace_file=str(directory/'trace.jsonl') if not error else None)


def summarize(rows):
    result=[]
    for g,c in sorted({(r['golden'],r['config']) for r in rows}):
        group=[r for r in rows if (r['golden'],r['config'])==(g,c)]
        item=dict(golden=g,config=c,runs=len(group),successes=sum(r['success'] for r in group),success_rate=sum(r['success'] for r in group)/len(group))
        for key in ('verified_pairs','steps','primitive_reads','execution_llm_calls','planner_llm_calls','total_llm_calls','prompt_tokens','completion_tokens','wall_seconds','inference_seconds','revisions'):
            values=[r[key] for r in group if type(r.get(key)) in (int,float)]
            item[key+'_n']=len(values)
            item[key+'_mean']=round(statistics.mean(values),4) if values else None
            item[key+'_sd']=round(statistics.stdev(values),4) if len(values)>1 else None
        result.append(item)
    return result


def csv_out(path,rows):
    if not rows:return
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('directory',type=Path);a=p.parse_args();root=a.directory
    manifest=json.loads((root/'manifest.json').read_text()); rows=[]
    for job in manifest['schedule']:
        d=root/f"{job['golden']}_{job['config']}_{job['repetition']:02d}"
        if (d/'run.json').exists():rows.append(measure(d))
    if not rows:p.error('No run metadata found')
    summary=summarize(rows);csv_out(root/'runs.csv',rows);csv_out(root/'summary.csv',summary)
    lines=['# Milestone 4 planning ablation','',f"Observed runs: {len(rows)}/{len(manifest['schedule'])} planned.", '', 'A = non-composite history controller; B = composites, planning disabled; C = composites + planning.', '', '| Golden | Config | Success | Mean reads (n) | Mean LLM calls (n) | Mean wall s (n) |','|---|---|---:|---:|---:|---:|']
    def fmt(r,key):
        v=r[key+'_mean'];return f'{v:.2f} ({r[key+"_n"]})' if v is not None else 'N/A'
    for r in summary:lines.append(f"| {r['golden']} | {r['config']} | {r['successes']}/{r['runs']} | {fmt(r,'primitive_reads')} | {fmt(r,'total_llm_calls')} | {fmt(r,'wall_seconds')} |")
    lines+=['','Means include all observed runs with that measurement, including failures; missing data are not imputed. CSV includes sample standard deviation and measurement counts. Success requires verified pair counts, correct date, sourced answer, expected planning configuration, and personalization evidence for G3. G3 uses a fixed December 4 date variant.','','A retains the historical controller; it is not the original midterm agent or unrestricted ReAct. Non-composite batch lookup primitive counts are unknown. Debug-log inference totals include planner calls only when log coverage agrees with trace call counts. Live results are not deterministic and do not establish causality or general accuracy.']
    (root/'summary.md').write_text('\n'.join(lines)+'\n');print('\n'.join(lines))

if __name__=='__main__':main()
