"""Offline grading tests; kept outside fingerprinted tests/ directory."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grade_evaluations as g


def job(run, spec, *, execution='completed', answer='A verified answer.', mechanical=None):
    path = run/'jobs'/spec['id']/'result.json'; path.parent.mkdir(parents=True,exist_ok=True)
    final = {'prompt':spec.get('prompt',''), 'answer':answer,'status':'answered','confidence':'high',
             'wall_s':1.2,'steps':2,'used_openai':False,'verified_recording_mbids':[],
             'recording_sources_not_batch_verified':[], 'tool_observations':[{'tool':'verify_recordings','result':{'ok':True,'data':{'recordings':[{'mbid':'fixture'}]}}}]}
    result = dict(id=spec['id'],suite=spec['suite'],execution=execution,attempt=f'jobs/{spec["id"]}/attempt-0001',job_wall_s=2.0,spec=spec)
    if execution=='completed' and spec['suite'] not in ('offline','setup'):
        result.update(final=final,turns=[final],session_totals={'wall_s':1.2,'logical_tool_calls':2,'llm_calls':1,'steps':2})
    if mechanical is not None: result['mechanical_pass']=mechanical
    path.write_text(json.dumps(result)); return path


@pytest.fixture
def run(tmp_path):
    specs=[dict(id='functional-H01-r1',suite='functional',prompt='Find a recording',expected='Verified recording',review='manual'),
           dict(id='functional-F09-r1',suite='functional',review='mechanical'),
           dict(id='ablation-planning-01-on',suite='ablations',component='planning',arm='on',pair='planning-01',prompt='Find a recording',expected='Verified recording',disable=[]),
           dict(id='ablation-planning-01-off',suite='ablations',component='planning',arm='off',pair='planning-01',prompt='Find a recording',expected='Verified recording',disable=['planning']),
           dict(id='offline-regression',suite='offline'), dict(id='functional-H02-r1',suite='functional',prompt='Pending'),
           dict(id='functional-H03-r1',suite='functional',prompt='Error')]
    (tmp_path/'manifest.json').write_text(json.dumps({'jobs':specs}))
    for spec in specs[:5]: job(tmp_path,spec,mechanical=True if spec.get('review')=='mechanical' else None)
    job(tmp_path,specs[-1],execution='error')
    return tmp_path


def test_filters_automatic_and_pending(run):
    s=g.ReviewStore(run)
    assert len(s.cases)==6 and len(s.specs)==7
    assert len(s.queue())==3
    assert len(s.queue(mode='Errors / automatic'))==3
    assert s.grade(s.cases['functional-F09-r1'])['correct']=='1'
    with pytest.raises(ValueError): s.save(s.cases['functional-F09-r1'],'0','')


def test_draft_resume_and_clear(run):
    s=g.ReviewStore(run); c=s.cases['functional-H01-r1']
    s.save(c,'1','verified',g.CHECKS[:2])
    assert not (run/'grades.csv').exists()
    t=g.ReviewStore(run); assert t.grade(c)['correct']=='1' and t.grade(c)['checklist']==list(g.CHECKS[:2])
    assert c.id not in [x.id for x in t.queue()]
    t.save(c,'','needs evidence'); assert g.ReviewStore(run).grade(c)['correct']==''


def test_blind_pair_and_order(run):
    s=g.ReviewStore(run); c=s.cases['ablation-planning-01-on']
    assert s.label(c,True).startswith('Blind case') and 'planning' not in s.label(c,True)
    assert not {'arm','component','pair','disable','id'} & g.visible_spec(c,True).keys()
    assert len(s.pair(c))==2
    assert [c.id for c in s.queue()]==[c.id for c in g.ReviewStore(run).queue()]
    assert 'verify_recordings' in g.evidence_text(c)


def test_live_runner_lock_allows_draft_but_blocks_publish(run):
    s=g.ReviewStore(run); c=s.cases['functional-H01-r1']
    with g.lock(run/'.lock'):
        s.save(c,'1','good')
        with pytest.raises(RuntimeError,match='Busy'): s.publish(lambda *_: {})
    assert s.grade(c)['correct']=='1' and not (run/'grades.csv').exists()


def test_changed_result_blocks_save_and_publish(run):
    s=g.ReviewStore(run); c=s.cases['functional-H01-r1']; s.save(c,'1','old result')
    job(run,c.spec,answer='New response')
    with pytest.raises(RuntimeError,match='Result changed'): s.save(c,'0','stale')
    out=s.publish(lambda *_: {})
    assert out['stale']==[c.id] and not g.csv_rows(run/'grades.csv')
    assert g.ReviewStore(run).grade(s.cases[c.id])['correct']==''


def test_external_grade_conflict_and_discard(run):
    s=g.ReviewStore(run); c=s.cases['functional-H01-r1']; s.save(c,'1','draft')
    external=dict(id=c.id,result_sha256=c.digest,correct='0',notes='other reviewer')
    g.write_csv(run/'grades.csv',{c.id:external})
    out=s.publish(lambda *_: {})
    assert out['conflicts']==[c.id] and g.csv_rows(run/'grades.csv')[c.id]==external
    s.discard(c); assert s.grade(c)['correct']=='0'


def test_formula_notes_and_idempotent_publish(run):
    s=g.ReviewStore(run); c=s.cases['functional-H01-r1']; s.save(c,'0','=danger')
    assert s.publish(lambda *_: {})['published']==1
    assert g.csv_rows(run/'grades.csv')[c.id]['notes']=="'=danger"
    assert not s.publish(lambda *_: {})['conflicts']


def test_preserves_external_grades_and_clears_on_request(run):
    s=g.ReviewStore(run); a=s.cases['functional-H01-r1']; b=s.cases['ablation-planning-01-off']
    old=dict(id=b.id,result_sha256=b.digest,correct='0',notes='external')
    g.write_csv(run/'grades.csv',{b.id:old})
    s.save(a,'1','good'); s.publish(lambda *_: {})
    assert g.csv_rows(run/'grades.csv')[b.id]==old
    s.save(a,'','uncertain'); s.publish(lambda *_: {})
    assert g.csv_rows(run/'grades.csv')[a.id]['correct']==''


def test_actual_harness_report_integration(run):
    s=g.ReviewStore(run); c=s.cases['functional-H01-r1']; s.save(c,'1','verified')
    for arm,grade in [('on','1'),('off','0')]: s.save(s.cases['ablation-planning-01-'+arm],grade,'reviewed')
    # Existing 0H report() is invoked under the exact same directory lock.
    before={p:p.read_bytes() for p in run.glob('jobs/*/result.json')}
    manifest=(run/'manifest.json').read_bytes()
    result=s.publish(); assert result['published']==3
    grades=g.csv_rows(run/'grades.csv'); assert grades[c.id]['correct']=='1'
    assert grades['functional-F09-r1']['correct']=='1'
    assert json.loads((run/'paired_ablations.json').read_text())[0]['on_correct']=='1'
    assert result['summary']['groups']['functional']['graded']==2
    assert all(p.read_bytes()==raw for p,raw in before.items()) and (run/'manifest.json').read_bytes()==manifest
    assert not s.publish()['conflicts']


def test_refresh_discovers_new_jobs(run):
    s=g.ReviewStore(run); spec=s.specs[-2]; assert spec['id'] not in s.cases
    job(run,spec); s.refresh(); assert spec['id'] in s.cases


def test_gui_smoke(run):
    import os
    if not os.getenv('DISPLAY'): pytest.skip('Requires X display; use xvfb-run for GUI smoke')
    import tkinter as tk
    root=tk.Tk()
    try:
        app=g.Grader(root,run); root.update()
        assert app.case and app.case.reviewable
        app.notes.insert('1.0','GUI test'); root.update()
        first=app.case.id
        assert app.save_grade('1',True)
        root.update()
        assert g.ReviewStore(run).drafts[first]['notes']=='GUI test'
        assert app.case.id!=first
        app.mode.set('Graded'); app.rebuild(); root.update()
        assert app.case.id==first
    finally: root.destroy()
