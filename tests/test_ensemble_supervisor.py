"""6C contract tests. Provider/model doubles are intentional, no live inference."""
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import SimpleNamespace, ModuleType
from uuid import uuid4
import sys
import json

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'/'code'))
from ensemble import supervisor as sup
from ensemble.checkpoints import Checkpoints, CheckpointError
from ensemble.messages import Request
from test_ensemble_pipeline import Trace, Registry, FakeAgent, make, ARTIST, RECORDING


def req(**kwargs):
    return Request(run_id=uuid4().hex,month=1,day=23,count=1,**kwargs)


def test_tool_budget_is_durable_and_global(tmp_path):
    p=make(tmp_path/'private'/'runs.db'); r=req()
    out=p.start('user',r,max_steps=20,max_tool_calls=1,account_binding='public-v1')
    assert out.status=='budget_exceeded' and out.completed==('research',)
    assert p.store.run_settings('user',r.run_id)==(1,1,'public-v1')
    assert p.registry.calls==['wikipedia_summary']
    again=make(p.store.path)
    assert again.resume('user',r.run_id,account_binding='public-v1').status=='budget_exceeded'
    assert again.registry.calls==[]


def test_resume_account_binding(tmp_path):
    p=make(tmp_path/'private'/'runs.db'); r=req(personalized=True)
    a=sup.account_binding(r,{'LISTENBRAINZ_USER':'account-a'})
    b=sup.account_binding(r,{'LISTENBRAINZ_USER':'account-b'})
    assert a!=b and 'account-a' not in a
    assert p.start('user',r,account_binding=a).status=='answered'
    with pytest.raises(CheckpointError): p.resume('user',r.run_id,account_binding=b)


def test_announced_id_is_already_durable(tmp_path):
    p=make(tmp_path/'private'/'runs.db'); r=req(); seen=[]
    def announced(run_id):
        seen.append(p.store.load('user',run_id)[0]); assert not p.registry.calls
    p.start('user',r,on_started=announced)
    assert seen==[r]


def test_preview_and_forget_are_scope_bound(tmp_path):
    path=tmp_path/'private'/'runs.db'
    assert Checkpoints.preview_count(path,'user')==0 and not path.exists()
    p=make(path); p.start('user',req()); p.start('other',req())
    assert Checkpoints.preview_count(path,'user')==1
    with pytest.raises(CheckpointError): p.store.forget('user',expected_count=0)
    assert p.store.forget('user',expected_count=1)==1
    assert p.store.count('user')==0 and p.store.count('other')==1


class Status(StrEnum):
    ANSWERED='answered'; LOW_CONFIDENCE='answered_low_confidence'; STUCK='stuck'; BUDGET_EXCEEDED='budget_exceeded'; POLICY_HALT='policy_halt'

@dataclass
class Result:
    answer:str; steps:int; used_openai:bool=False; tool_log:list=field(default_factory=list)
    status:Status=Status.ANSWERED; confidence:str='medium'; sources:list=field(default_factory=list)
    @property
    def final_answer(self): return dict(answer=self.answer,status=self.status.value,confidence=self.confidence,sources=self.sources)

@dataclass
class Evidence:
    historical:bool=False; day:tuple|None=None; applicable:bool=False; recording_scope:bool=False
    events:list=field(default_factory=list); recordings:dict=field(default_factory=dict)
    nonrecording_ids:set=field(default_factory=set); wikipedia:set=field(default_factory=set)

class OutcomeTrace:
    def __init__(self,trace): self.trace=trace; self.outcome='not_run'
    def emit(self,event,**fields):
        if event=='validator_outcome': self.outcome=fields['outcome']
        self.trace.emit(event,**fields)

class Validator:
    def __init__(self,model,trace): self.model=model; self.trace=trace
    def validate(self,result,prompt,evidence,**kwargs):
        assert str(RECORDING) in evidence.recordings
        self.model.generate(prompt,system='test judge')
        self.trace.emit('validator_outcome',outcome='pass',revisions=0)
        return result

class Model:
    def __init__(self): self.calls=[]; self.last_metrics={'prompt_eval_count':20,'eval_count':5}
    def generate(self,prompt,*,system=None): self.calls.append((prompt,system)); return 'pass'
    def close(self): pass

class Session:
    def __init__(self): self.private=False; self.evidence=None
    def observe_request(self,prompt): self.private |= 'session-only' in prompt
    def observe_evidence(self,evidence): self.evidence=evidence

class Episodes:
    def __init__(self): self.calls=[]
    def remember(self,*args): self.calls.append(args); return 'good'

class Agent:
    def __init__(self,episodic=True):
        self.session_context=Session(); self.episodic=Episodes() if episodic else None
        self.runtime_mode='online'; self._wikipedia_registered=True; self.registry=Registry(); self.trace=Trace()
        self.local=Model(); self.max_steps=20; self.max_tool_calls=16; self.planning=True; self.validator_enabled=True
        self._history=[]; self.last_episodic_status=None; self.baseline_calls=[]
    def ask(self,prompt,**kwargs): self.baseline_calls.append((prompt,kwargs)); return Result('baseline',0)

@pytest.fixture
def contracts(monkeypatch):
    """Explicit test doubles for imported baseline contracts; real integration below."""
    for name,attributes in {
        'execution':{'AgentResult':Result,'RunStatus':Status},
        'validator':{'Evidence':Evidence,'wiki_key':lambda url:url,'FinalAnswerValidator':Validator,'violations':lambda *a:[]},
        'episodic':{'OutcomeTrace':OutcomeTrace},
    }.items():
        mod=ModuleType(name); mod.__dict__.update(attributes); monkeypatch.setitem(sys.modules,name,mod)
    monkeypatch.setattr(sup,'normalize_request',lambda prompt: req(personalized='personalized' in prompt) if 'history' in prompt else None)
    monkeypatch.setattr(sup,'build_specialists',lambda **kwargs:{s:FakeAgent(s) for s in ('research','matching','curation')})


def adapter(tmp_path,agent,**kwargs):
    return sup.Supervisor(agent,checkpoint_path=tmp_path/'private'/'runs.db',environ={'ENCORE_USER_ID':'user','LISTENBRAINZ_USER':'account'},**kwargs)


def test_supervisor_renders_validates_and_resumes_without_provider_replay(tmp_path,contracts):
    a=Agent(); s=adapter(tmp_path,a)
    result=s.ask('history public request',allow_cloud=False)
    assert result.status==Status.ANSWERED and str(RECORDING) in result.answer
    assert s.last_metadata['architecture']=='multi_agent' and s.last_metadata['tool_calls']==2
    assert len(a.local.calls)==1 and len(a.episodic.calls)==1
    assert a.session_context.evidence.recordings[str(RECORDING)]['title']=='Fixture Song'
    run_id=s.last_metadata['run_id']; a._wikipedia_registered=False
    resumed=s.resume(run_id,allow_cloud=False)
    assert resumed.answer==result.answer and s.last_metadata['resumed']
    assert len(a.registry.calls)==2 and len(a.episodic.calls)==1
    # Current design revalidates the deterministic final rendering on resume.
    assert len(a.local.calls)==2
    assert any(e=='resume' and f['run_id']==run_id for e,f in a.trace.events)


def test_ablation_and_private_session_fall_back_without_checkpoint(tmp_path,contracts):
    a=Agent(); s=adapter(tmp_path,a,enabled=False)
    assert s.ask('history public request').answer=='baseline'
    assert not s.path.exists() and s.last_metadata is None
    s.enabled=True
    assert s.ask('session-only history request').answer=='baseline'
    assert s.ask('history public request').answer=='baseline'
    assert not s.path.exists() and len(a.baseline_calls)==3


def test_openai_explicit_public_only(tmp_path,contracts,monkeypatch):
    cloud=Model(); llm=ModuleType('llm'); llm.LLM=lambda provider: cloud
    monkeypatch.setitem(sys.modules,'llm',llm)
    a=Agent(episodic=False); s=adapter(tmp_path,a,judge='openai')
    with pytest.raises(ValueError): s.ask('history request',allow_cloud=False)
    with pytest.raises(ValueError): s.ask('history personalized request',allow_cloud=True)
    assert not cloud.calls and not s.path.exists()
    result=s.ask('history original-user-prose',allow_cloud=True)
    assert result.used_openai and len(cloud.calls)==1 and not a.local.calls
    assert 'original-user-prose' not in str(cloud.calls) and 'account' not in str(cloud.calls)


def test_openai_rejected_if_episodic_enabled(tmp_path,contracts):
    s=adapter(tmp_path,Agent(),judge='openai')
    with pytest.raises(ValueError): s.ask('history request',allow_cloud=True)
    assert not s.path.exists()


def test_parser_and_original_parser_contract(monkeypatch):
    # Only substitute fault-injection's constant if the baseline is unavailable.
    try: import fault_injection
    except ModuleNotFoundError:
        fake=ModuleType('fault_injection'); fake.FAULTS=(); monkeypatch.setitem(sys.modules,'fault_injection',fake)
    from cli import build_parser
    from encore import validate_args
    p=build_parser(ensemble=True)
    args=p.parse_args(['--disable','multi_agent','--local-only','history request'])
    validate_args(p,args)
    with pytest.raises(SystemExit): build_parser().parse_args(['--disable','multi_agent'])
    with pytest.raises(SystemExit): validate_args(p,p.parse_args(['--resume','a'*32,'--disable','multi_agent']))
    with pytest.raises(SystemExit): validate_args(p,p.parse_args(['--ensemble-judge','openai','--local-only','history request']))
    validate_args(p,p.parse_args(['--ensemble-judge','openai','--disable','episodic','history request']))


def test_real_repository_renderer_and_validator(tmp_path):
    pytest.importorskip('execution'); validator=pytest.importorskip('validator')
    p=make(tmp_path/'private'/'runs.db'); r=req()
    outcome=p.start('user',r); result=sup.render(r,outcome)
    evidence=sup.validator_evidence(r,outcome)
    assert result.status.value=='answered' and not validator.violations(result,evidence)
    assert str(RECORDING) in evidence.recordings


def test_real_request_normalization():
    pytest.importorskip('history_evidence'); pytest.importorskip('history_preferences')
    r=sup.normalize_request('Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording.')
    assert (r.month,r.day,r.genre,r.count,r.personalized)==(1,23,'jazz',1,False)


def test_real_admin_deletes_checkpoints_and_preserves_other_users(tmp_path,capsys):
    pytest.importorskip('memory_admin')
    from encore import admin_operation
    path=tmp_path/'private'/'runs.db'; p=make(path)
    p.start('user',req()); p.start('other',req())
    memory=tmp_path/'nonexistent.sqlite3'
    assert not admin_operation(memory,'user',path,forget=True,confirm=lambda _: 'no',json_output=True)
    assert p.store.count('user')==1
    assert admin_operation(memory,'user',path,forget=True,confirm=lambda _: 'yes',json_output=True)
    assert p.store.count('user')==0 and p.store.count('other')==1
    assert json.loads(capsys.readouterr().out.splitlines()[-1])['checkpoint_runs']==1
