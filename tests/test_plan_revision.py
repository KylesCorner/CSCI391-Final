"""Deterministic revision tests, independent of live providers and inference."""
from dataclasses import replace
from types import SimpleNamespace as NS
import pytest
from test_plan_executor import setup, discover, observe, state, Flow, Trace, Base
from plan_executor import (PlanExecutor, planned_workflow, stages, MAX_REVISIONS,
                           DISCOVER, BIO, ARTIST, CATALOG, RECORD, FINAL)
from plan_state import StepStatus, PlanError


def stall(p):
    for _ in range(3):
        observe(p, BIO)
    assert p.stop_reason == 'no_progress_limit'


def alternatives():
    return [(BIO, {'title': 'New candidate'}), (BIO, {'title': 'Another candidate'})]


def revise(p, **kwargs):
    return p.revise(alternatives(), **({'remaining_reads': 25, 'remaining_steps': 15} | kwargs))


def test_revision_replaces_failed_step_preserves_evidence_and_rewires_answer():
    f,t,p=setup(); discover(f,p)
    f.target=2
    f.pairs.append(({'artist':'Already verified'},{}))
    complete=p.state.get('discovery')
    observe(p, BIO, lambda:f.evidence.verified.append('A'))
    stall(p)
    old=p.state
    assert revise(p)
    assert p.revision==1 and p.state.get('discovery')==complete
    assert old.get('investigation').status is StepStatus.FAILED
    new=p.active(); assert new.spec.step_id=='investigation_revision_1'
    assert new.attempts==0 and new.no_progress==0
    assert p.state.get('answer').spec.dependencies==(new.spec.step_id,)
    assert len(f.pairs)==1 and f.evidence.verified==['A']
    assert p.reads_by_role['investigation']==4
    assert p.options(alternatives())==alternatives()[:1]
    assert '[!]' in '\n'.join(t.events[-1]['previous_markdown_lines'])
    assert t.events[-1]['event']=='plan_revision' and t.events[-1]['stage_reads']==4
    observe(p,RECORD,lambda:f.pairs.append(({'artist':'New candidate'},{})))
    p.finish(NS(status=NS(value='answered'),tool_log=[{'tool':FINAL,'result':{'ok':True}}]))
    assert p.state.complete and t.events[-1]['revisions']==1
    assert t.events[-1]['archived_failed_steps']==['investigation']


def test_revision_limit():
    f,t,p=setup(); discover(f,p)
    for _ in range(MAX_REVISIONS):
        stall(p); assert revise(p)
    stall(p); assert not revise(p)
    assert p.revision==MAX_REVISIONS and p.stop_reason=='no_progress_limit'
    assert t.events[-1]['reason']=='revision_limit_exhausted'
    assert not p.options(alternatives())
    n=len(t.events); assert not revise(p); assert len(t.events)==n

@pytest.mark.parametrize('kwargs',[{'remaining_reads':0},{'remaining_steps':0}])
def test_global_budget_prevents_revision(kwargs):
    f,t,p=setup(); discover(f,p); stall(p)
    assert not revise(p,**kwargs)
    assert t.events[-1]['reason']=='global_budget_exhausted'


def test_no_remaining_actions():
    f,t,p=setup(); discover(f,p); stall(p)
    assert not p.revise([],remaining_reads=10,remaining_steps=10)
    assert t.events[-1]['reason']=='no_remaining_eligible_actions'


def test_discovery_error_is_not_retried():
    f,t,p=setup(); observe(p,DISCOVER,ok=False)
    assert not revise(p)
    assert t.events[-1]['reason']=='unsupported_failed_stage'


def test_absolute_stage_budget_not_reset():
    f,t,p=setup(); discover(f,p); f.target=100
    for i in range(26):
        observe(p,ARTIST,lambda i=i:f.evidence.artist_ids.update({str(i):'id'}))
    stall(p); assert revise(p)
    assert p.reads_by_role['investigation']==29
    observe(p,ARTIST,lambda:f.evidence.artist_ids.update(last='id'))
    assert p.stop_reason=='step_read_budget_exhausted'
    assert p.reads_by_role['investigation']==30 and not revise(p)


def test_state_rejects_weakened_completion_or_tool_authority():
    f,t,p=setup(); discover(f,p); stall(p)
    old=p.state.get('investigation').spec
    names=set().union(*(s[1] for s in stages(False)))
    for replacement in (replace(old,step_id='new',completion='anything'),
                        replace(old,step_id='new',tools=(BIO,)),
                        replace(old,step_id='new',dependencies=()),
                        replace(old,step_id='discovery')):
        with pytest.raises(PlanError):
            p.state.replace_failed(old.step_id,replacement,allowed_tools=names)
    assert p.state.get('investigation').status is StepStatus.FAILED


def test_wrapper_revision_only_at_explicit_boundary():
    f=Flow(); w=planned_workflow(Base,f.evidence,'request',Trace(),state())
    assert w._allowed(DISCOVER,{'month':1,'day':23},w._options())
    w.evidence.candidates['A']='A'; w.observe(DISCOVER,{}, {'ok':True})
    # Emulate three failed distinct candidate reads; composite code calls _options
    # between reads, but cannot trigger revision until next top-level chat.
    for i in range(3):
        args={'title':f'Bad {i}'}; w.raw=[(BIO,args)]
        assert w._allowed(BIO,args,w._options())
        w.observe(BIO,args,{'ok':True})
    w.raw=alternatives()
    assert not w._options() and w.plan.revision==0
    assert w.revise_if_needed(remaining_reads=5,remaining_steps=5)
    assert w._options()==alternatives()[:1]
