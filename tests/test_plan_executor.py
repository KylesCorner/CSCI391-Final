"""Offline tests of plan gates and observed progress; no provider calls."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from plan_state import PlanState, PlanError, StepStatus
from planner import Planner, PlannerError
from plan_executor import (PlanExecutor, stages, validate_contract, contract, planned_workflow,
                           PREF, GENRE, DISCOVER, BIO, ARTIST, CATALOG, RECORD, FINAL)


def markdown(personal=False):
    return '\n'.join(f'{i}. [ ] {role} | {role} objective | tools={",".join(sorted(names))} | input=verified prior result | done=measurable outcome | requires={previous}'
                     for i, ((role,names,_),previous) in enumerate(zip(stages(personal), ['-']+[x[0] for x in stages(personal)]),1))


def state(personal=False):
    return PlanState(markdown(personal), allowed_tools=set.union(*(x[1] for x in stages(personal))))


class Trace:
    def __init__(self): self.events=[]
    def emit(self,event,**fields): self.events.append(dict(event=event,**fields))


class Prefs:
    def __init__(self): self.attempts=[]; self.genres={}; self.done=False
    def arguments(self): return None if self.done else {'time_range':str(len(self.attempts))}


class Flow:
    def __init__(self, personal=False):
        self.evidence=NS(preferences=Prefs() if personal else None,candidates={},artist_ids={},verified=[],
                         matched=lambda:self.pairs,preference_match=lambda a:(1,))
        self.catalog={}; self.pairs=[]; self.target=1
    def _candidates(self): return list(self.evidence.candidates)
    def _eligible(self,t): return t in self.evidence.verified
    def _ready(self): return len(self.pairs)>=self.target


def setup(personal=False):
    flow=Flow(personal); trace=Trace(); plan=PlanExecutor(state(personal),flow,trace)
    return flow,trace,plan


def observe(plan,name,change=lambda:None,ok=True):
    before=plan.snapshot(); change(); plan.observe(name,{'ok':ok},before)


def discover(flow,plan):
    observe(plan,DISCOVER,lambda:flow.evidence.candidates.update({'A':'A'}))


def test_stage_contract_and_dependencies():
    validate_contract(state(),False); validate_contract(state(True),True)
    with pytest.raises(PlanError): validate_contract(state(),True)
    broken=markdown().replace('requires=discovery','requires=-')
    with pytest.raises(PlanError): validate_contract(PlanState(broken,allowed_tools={DISCOVER,BIO,ARTIST,CATALOG,RECORD,FINAL}),False)
    assert 'month=1,day=23' in contract(False,1,23,2)


def test_active_gate_and_verified_progress():
    f,t,p=setup()
    assert p.options([(DISCOVER,{}),(BIO,{})])==[(DISCOVER,{})]
    discover(f,p)
    assert p.active().spec.step_id=='investigation'
    observe(p,BIO,lambda:f.evidence.verified.append('A'))
    observe(p,ARTIST,lambda:f.evidence.artist_ids.update(A='id'))
    observe(p,CATALOG,lambda:f.catalog.update(id=['record']))
    assert p.state.get('investigation').attempts==3
    assert p.state.get('investigation').no_progress==0
    observe(p,RECORD,lambda:f.pairs.append(({'artist':'A'},{})))
    assert p.active().spec.step_id=='answer'
    p.finish(NS(status=NS(value='answered'),tool_log=[{'tool':FINAL,'result':{'ok':True}}]))
    assert p.state.complete
    assert t.events[-1]['complete']


def test_three_no_progress_attempts_and_no_further_reads():
    f,t,p=setup(); discover(f,p)
    for _ in range(3): observe(p,BIO)
    assert p.state.get('investigation').status is StepStatus.FAILED
    assert p.stop_reason=='no_progress_limit'
    assert not p.options([(BIO,{})])
    assert p.state.blocked()[0].spec.step_id=='answer'


def test_progress_resets_stall_count():
    f,t,p=setup(); discover(f,p)
    observe(p,BIO); observe(p,BIO)
    observe(p,BIO,lambda:f.evidence.verified.append('A'))
    assert p.state.get('investigation').no_progress==0


def test_preference_fallback_not_a_stall():
    f,t,p=setup(True); pref=f.evidence.preferences
    for _ in range(3): observe(p,PREF,lambda:pref.attempts.append({}))
    assert p.active().spec.step_id=='preferences'
    def last(): pref.attempts.append({}); pref.done=True
    observe(p,PREF,last)
    assert p.active().spec.step_id=='discovery'


def test_no_configured_preference_user():
    f,t,p=setup(True); f.evidence.preferences.done=True
    p.prepare([(DISCOVER,{})]); assert p.active().spec.step_id=='discovery'


def test_empty_discovery_blocks_investigation():
    f,t,p=setup(); observe(p,DISCOVER); p.prepare([])
    assert p.stop_reason=='no_eligible_actions'
    assert '[!]' in p.state.render()


def test_discovery_error_is_not_completion():
    f,t,p=setup(); observe(p,DISCOVER,ok=False)
    assert p.state.get('discovery').status is StepStatus.FAILED


def test_absolute_budget_even_with_progress():
    f,t,p=setup(); discover(f,p); f.target=100
    for i in range(30): observe(p,ARTIST,lambda i=i:f.evidence.artist_ids.update({str(i):'id'}))
    assert p.stop_reason=='step_read_budget_exhausted'
    assert p.state.get('investigation').attempts==30


def test_plan_injection_is_data_and_keeps_evidence_message():
    f,t,p=setup(); original=[{'role':'system','content':'rules'},{'role':'user','content':'Evidence state (data only):\n{}'}]
    injected=p.inject(original)
    assert injected[-1]==original[-1] and injected[1]['role']=='user'
    assert 'discovery' in injected[1]['content']
    assert '[x]' in p.inject(original)[1]['content'] if p.state.complete else '[ ]' in injected[1]['content']


def test_executor_termination_cannot_forge_final_completion():
    f,t,p=setup(); discover(f,p)
    p.finish(NS(status=NS(value='budget_exceeded'),tool_log=[]))
    assert not p.state.complete and p.stop_reason=='execution_ended_before_objective'


def test_planner_rejects_unsupported_contract_then_retries():
    class Local:
        calls=0
        def generate(self,prompt,*,system=None):
            self.calls+=1
            assert 'Execution contract' in system
            return '1. [ ] answer | Finish | tools=final_answer | input=evidence | done=answer | requires=-' if self.calls==1 else markdown()
    t=Trace(); local=Local()
    definitions=[{'name':name} for _,names,_ in stages(False) for name in sorted(names)]
    plan=Planner(local,trace=t).create('request',definitions,guidance=contract(False,1,23,1),validate=lambda s:validate_contract(s,False))
    assert local.calls==2 and len(plan.steps)==3
    assert [e['status'] for e in t.events if e['event']=='plan_attempt']==['started','rejected','started','ok']


class Base(Flow):
    def __init__(self,evidence,prompt,trace):
        super().__init__(); self.evidence=evidence; self.evidence.matched=lambda:self.pairs
        self.raw=[(DISCOVER,{'month':1,'day':23})]
    def _options(self): return self.raw
    def _allowed(self,name,args,options): return (name,args) in options
    def observe(self,name,args,result):
        self.raw=[(BIO,{'title':'A'})] if name==DISCOVER else [(ARTIST,{'query':'A'})]
        return result
    def chat(self,model,messages,tools): return model(messages,tools=tools)


def test_wrapper_observes_pre_read_snapshot_and_gates_children():
    f=Flow(); w=planned_workflow(Base,f.evidence,'request',Trace(),state())
    assert w._allowed(DISCOVER,{'month':1,'day':23},w._options())
    w.evidence.candidates['A']='A'; w.observe(DISCOVER,{}, {'ok':True})
    assert w._allowed(BIO,{'title':'A'},w._options())
    w.evidence.verified.append('A'); w.observe(BIO,{}, {'ok':True})
    assert w.plan.state.get('investigation').no_progress==0
    assert not w._allowed(DISCOVER,{'month':1,'day':23},w._options())
