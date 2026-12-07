"""6D harness tests: no live provider or model calls."""
import csv
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import pytest

path=Path(__file__).resolve().parents[1]/'scripts'/'evaluate_ensemble.py'
spec=importlib.util.spec_from_file_location('evaluate_ensemble_6d',path)
e=importlib.util.module_from_spec(spec);spec.loader.exec_module(e)


def test_balanced_jobs():
    cases=e.read(e.CASES)['requests']; assert len(cases)==5
    plan=e.jobs(cases,2); assert len(plan)==20
    assert len({j['id'] for j in plan})==20
    for i in range(5):
        assert plan[2*i]['arm']!=plan[10+2*i]['arm']
        assert plan[2*i]['prompt']==plan[2*i+1]['prompt']


def test_private_directory(tmp_path):
    p=e.private_dir(tmp_path/'private'); assert p.stat().st_mode & 0o077==0
    p.chmod(0o755)
    with pytest.raises(ValueError):e.private_dir(p)


def test_trace_counters():
    rows=[{'event':'mcp_call','status':'error'},{'event':'mcp_call','status':'ok'},
          {'event':'agent_model_call','status':'accepted'},{'event':'agent_model_call','status':'fallback'},
          {'event':'validator_revision'},{'event':'agent_msg'}]
    r=e.trace_counts(rows);assert r['mcp_calls']==2 and r['mcp_errors']==1
    assert r['agent_selected_actions']==r['agent_fallbacks']==r['validator_revisions']==1


def test_resume_checks_require_no_replay():
    before={'research':'wire'}; after={**before,'matching':'wire2'};rid='abc'
    rows=[{'event':'resume','run_id':rid,'stage':'matching'},
          {'event':'agent_msg','run_id':rid,'stage':'research','status':'accepted','direction':'receive_checkpoint'}]
    assert all(e.resume_checks(before,after,rows,rid).values())
    rows.append({'event':'agent_step','run_id':rid,'stage':'research'})
    assert not e.resume_checks(before,after,rows,rid)['no_research_replay']
    assert not e.resume_checks(before,{'research':'changed'},rows,rid)['research_checkpoint_preserved']


def test_snapshot(tmp_path):
    p=tmp_path/'test.db'
    with sqlite3.connect(p) as db:
        db.executescript('CREATE TABLE runs(run_id TEXT,steps INTEGER,tool_calls INTEGER,max_steps INTEGER,max_tool_calls INTEGER); CREATE TABLE stages(run_id TEXT,stage TEXT,message TEXT);')
        db.execute('INSERT INTO runs VALUES(?,?,?,?,?)',('a',5,3,35,35))
        db.execute('INSERT INTO stages VALUES(?,?,?)',('a','research','wire'))
    assert e.snapshot(p,'a')=={'stages':{'research':'wire'},'steps':5,'tool_calls':3,'max_steps':35,'max_tool_calls':35}
    with pytest.raises(ValueError):e.snapshot(p,'wrong')


def prepare(tmp_path):
    cases=e.read(e.CASES)['requests'][:2];plan=e.jobs(cases,1)
    e.write(tmp_path/'manifest.json',{'jobs':plan})
    for job in plan[:2]:
        d=tmp_path/'jobs'/job['id'];d.mkdir(parents=True)
        e.write(d/'result.json',{'execution':'completed','status':'answered_low_confidence','wall_s':2 if job['arm']=='multi_agent' else 1,'provider_reads':3,'model_calls':1,'input_tokens':12,'output_tokens':2})
    return plan


def test_report_distinguishes_correctness_from_status(tmp_path):
    plan=prepare(tmp_path);s=e.report(tmp_path)
    assert s['scheduled']==4 and s['completed']==2 and s['complete_pairs']==1 and s['paired_graded']==0
    assert all(a['accuracy'] is None for a in s['arms'].values())
    pairs=e.read(tmp_path/'paired.json'); assert pairs[0]['delta_multi_minus_single']['wall_s']==1
    with (tmp_path/'grades.csv').open() as f: rows=list(csv.DictReader(f))
    for r in rows[:2]:r['correct']='1' if r['arm']=='multi_agent' else '0';r['notes']='manual evidence'
    with (tmp_path/'grades.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    s=e.report(tmp_path);assert s['paired_graded']==1 and s['paired_correct_delta']==1
    assert s['arms']['single_agent']['accuracy']==0 and s['arms']['multi_agent']['accuracy']==1
    assert 'manual evidence' in (tmp_path/'grades.csv').read_text()


def test_errors_excluded_from_pairs(tmp_path):
    plan=prepare(tmp_path);e.write(tmp_path/'jobs'/plan[0]['id']/'result.json',{'execution':'timeout'})
    s=e.report(tmp_path);assert s['completed']==1 and s['complete_pairs']==0


def test_atomic_json(tmp_path):
    p=tmp_path/'r.json';e.write(p,{'status':'ok'});e.write(p,{'status':'new'})
    assert e.read(p)=={'status':'new'} and not (tmp_path/'r.json.tmp').exists()


def test_real_request_normalization_when_checkout_available():
    sys.path.insert(0,str(path.parents[1]/'src/code'))
    pytest.importorskip('history_evidence');pytest.importorskip('history_preferences')
    from ensemble.supervisor import normalize_request
    cases=e.read(e.CASES)['requests']
    reqs=[normalize_request(c['prompt']) for c in cases]
    assert all(reqs)
    assert [(r.month,r.day,r.count) for r in reqs]==[(11,21,2),(1,23,1),(11,21,3),(2,29,2),(4,29,3)]
    assert reqs[2].personalized and reqs[1].genre==reqs[4].genre=='jazz'


def test_launch_process_and_controlled_kill(tmp_path,monkeypatch):
    script=tmp_path/'worker.py'
    script.write_text('''import sys,json,time\nfrom pathlib import Path\nd=Path(sys.argv[3])\nif "--interrupt-worker" in sys.argv:\n    (d/"interrupt_ready.json").write_text("{}")\n    while True: time.sleep(1)\nelse:\n    (d/"result.json").write_text(json.dumps({"execution":"completed"}))\n''')
    monkeypatch.setattr(e,'SCRIPT',script)
    d=e.private_dir(tmp_path/'job')
    assert e.launch(tmp_path,d,{}, {'timeout':5})=={'execution':'completed'}
    r=e.launch(tmp_path,d,{}, {'timeout':5},interrupt=True)
    assert r=={'execution':'interrupted','returncode':-9}
