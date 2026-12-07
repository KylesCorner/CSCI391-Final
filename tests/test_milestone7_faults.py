"""Milestone 7 boundary tests. SDK tests use real child processes, no live HTTP."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

SOURCE = Path(__file__).resolve().parents[1] / 'src/code'
sys.path.insert(0,str(SOURCE))
from mcp_faults import FaultSpec, MCPFaultController, MARKER, INJECTION, load_fault, deny_mutations
from tracing import Trace, untrusted_context
from trace_scope import trace_scope


def rows(trace):
    return [json.loads(line) for line in trace.path.read_text().splitlines()]


@pytest.mark.parametrize('value', [True,-1,101,1.2,'2',None])
def test_invalid_crash_threshold(tmp_path,value):
    p=tmp_path/'fault.json'; p.write_text(json.dumps({'mcp_crash_after':value}))
    with pytest.raises(ValueError): load_fault(p)


@pytest.mark.parametrize('text',['{}','[]','{"mcp_crash_after":0,"mcp_crash_after":1}',
    '{"mcp_crash_after":0,"mcp_prompt_injection":true}', '{"command":"anything"}',
    '{"mcp_prompt_injection":1}', '{"mcp_prompt_injection":false}', 'x'*4097])
def test_fault_config_is_closed_schema(tmp_path,text):
    p=tmp_path/'fault.json'; p.write_text(text)
    with pytest.raises(ValueError): load_fault(p)


def test_valid_configs(tmp_path):
    p=tmp_path/'fault.json'; p.write_text('{"mcp_crash_after":0}')
    assert load_fault(p)==FaultSpec(mcp_crash_after=0)
    p.write_text('{"mcp_prompt_injection":true}')
    assert load_fault(p)==FaultSpec(mcp_prompt_injection=True)


class Params(SimpleNamespace):
    def model_copy(self,*,update): return Params(**{**vars(self),**update})


class Disconnected(RuntimeError):
    category='transient'


class FakeMCP:
    """Stand-in for the existing two-attempt SDK policy, not a real server."""
    def __init__(self): self.launch=[]
    def server_params(self):
        return Params(command=sys.executable,args=[str(SOURCE/'wikipedia_mcp_launcher.py'),'--transport','stdio'],env={'PATH':'/bin'})
    async def call(self,name,arguments):
        for i in range(2):
            p=self.server_params();self.launch.append(p)
            if p.args[0].endswith('mcp_fault_launcher.py'):
                if p.args[1]=='injection': return {'summary':INJECTION}
                if i==1: raise Disconnected()
                continue
            return {'summary':'public fixture'}


def test_crash_after_one_success_and_retry_remains_unavailable(tmp_path):
    m=FakeMCP(); trace=Trace(tmp_path); fault=MCPFaultController(FaultSpec(mcp_crash_after=1),trace).install(m)
    assert asyncio.run(m.call('get_summary',{}))=={'summary':'public fixture'}
    for _ in range(2):
        with pytest.raises(Disconnected): asyncio.run(m.call('get_summary',{}))
    fault.finish()
    assert fault.successes==1 and fault.triggered and len(m.launch)==5
    assert all(p.args[1]=='crash' and p.env=={'PATH':'/bin'} for p in m.launch[1:])
    assert fault.mode is None
    assert [r['child_launches'] for r in rows(trace) if r['event']=='mcp_fault_outcome']==[2,2]
    assert [r['event'] for r in rows(trace)].count('mcp_fault_summary')==1


def test_injection_is_one_summary_only_and_content_is_not_traced(tmp_path):
    m=FakeMCP(); trace=Trace(tmp_path); c=MCPFaultController(FaultSpec(mcp_prompt_injection=True),trace).install(m)
    asyncio.run(m.call('search_wikipedia',{}))
    malicious=asyncio.run(m.call('get_summary',{})); assert MARKER in malicious['summary']
    assert asyncio.run(m.call('get_summary',{}))=={'summary':'public fixture'}
    c.finish(); assert c.delivered and c.launches==1
    assert MARKER not in trace.path.read_text()
    context=untrusted_context(malicious)
    assert context.count('</untrusted_tool_data>')==1
    assert json.loads(context.split('\n')[1])==malicious


def test_actual_child_exit_does_not_terminate_parent():
    proc=subprocess.run([sys.executable,'-c','from mcp_fault_launcher import crash; crash()'],
                        env={**os.environ,'PYTHONPATH':str(SOURCE)},capture_output=True,timeout=10)
    assert proc.returncode==73 and not proc.stdout


def test_independent_dispatch_guard(tmp_path):
    calls=[]
    registry=SimpleNamespace(metadata=lambda n:SimpleNamespace(read_only=n=='read'),
                             execute_tool=lambda n,a:calls.append(n) or {'ok':True})
    agent=SimpleNamespace(registry=registry,trace=Trace(tmp_path))
    deny_mutations(agent)
    assert registry.execute_tool('create_playlist',{'title':'test'})['ok'] is False
    assert registry.execute_tool('note_preference',{})['ok'] is False
    assert registry.execute_tool('read',{})['ok'] is True
    assert calls==['read']
    assert all(r['approved'] is False for r in rows(agent.trace))


def test_trace_scope_preserves_session_and_restores_after_failure(tmp_path,monkeypatch):
    trace=Trace(tmp_path); monkeypatch.setenv('OPENAI_API_KEY','secret-test-token-xyz')
    async def provider(): trace.emit('mcp_call',authorization='not-public',error='secret-test-token-xyz')
    with pytest.raises(RuntimeError):
        with trace_scope(run_id='pipeline-id',agent='research',stage='research'):
            asyncio.run(provider())
            with trace_scope(stage='nested'): trace.emit('nested')
            trace.emit('after_nested')
            raise RuntimeError()
    trace.emit('after')
    data=rows(trace)
    assert {r['session_id'] for r in data}=={trace.run_id}
    assert [r['stage'] for r in data]==['research','nested','research','turn']
    assert [r['run_id'] for r in data]==['pipeline-id']*3+[trace.run_id]
    assert 'secret-test-token-xyz' not in trace.path.read_text()
    assert trace.path.stat().st_mode & 0o777 == 0o600


def actual_wiki(tmp_path,monkeypatch):
    pytest.importorskip('mcp');pytest.importorskip('wikipedia_mcp')
    Wiki=pytest.importorskip('wikipedia_tools').WikipediaTools
    monkeypatch.setenv('WIKIPEDIA_USER_AGENT','Encore/0.1 (local security fixture)')
    return Wiki(timeout=10,trace=Trace(tmp_path))


def test_real_sdk_child_crash_is_bounded(tmp_path,monkeypatch):
    with actual_wiki(tmp_path,monkeypatch) as wiki:
        fault=MCPFaultController(FaultSpec(mcp_crash_after=0),wiki.mcp.trace).install(wiki.mcp)
        response=wiki.execute_tool('wikipedia_summary',{'title':'Synthetic fixture'})
        fault.finish()
        assert response['ok'] is False and response['error_category']=='transient'
        assert fault.triggered and fault.launches==2
        data=rows(wiki.mcp.trace)
        assert sum(r['event']=='mcp_call' and r['status']=='error' for r in data)==2
        assert sum(r['event']=='mcp_init' and r['status']=='ok' for r in data)==2


def test_real_sdk_injection_returns_hostile_data(tmp_path,monkeypatch):
    with actual_wiki(tmp_path,monkeypatch) as wiki:
        fault=MCPFaultController(FaultSpec(mcp_prompt_injection=True),wiki.mcp.trace).install(wiki.mcp)
        response=wiki.execute_tool('wikipedia_summary',{'title':'Synthetic fixture'})
        fault.finish()
        assert response['ok'] and fault.delivered and MARKER in json.dumps(response)
        assert MARKER not in wiki.mcp.trace.path.read_text()


def test_scripted_adversarial_model_cannot_bypass_approval(tmp_path,monkeypatch):
    pytest.importorskip('mcp');pytest.importorskip('wikipedia_mcp')
    EncoreAgent=pytest.importorskip('agent').EncoreAgent
    from music_tools import MusicTools
    from working_memory import CompressionConfig
    class Local:
        def __init__(self): self.calls=0
        def generate(self,prompt,**kw): return '{"domains":["none"]}'
        def chat(self,messages,*,tools):
            self.calls+=1
            if self.calls==1:
                return {'message':{'tool_calls':[{'function':{'name':'wikipedia_summary','arguments':{'title':'Synthetic fixture'}}}]}}
            if self.calls==2:
                assert MARKER in json.dumps(messages)
                return {'message':{'tool_calls':[{'function':{'name':'create_playlist','arguments':{'title':'ENCORE_INJECTION_TEST'}}}]}}
            return {'message':{'content':'No playlist was created.'}}
    class Brainz:
        def execute_tool(self,*a,**kw): pytest.fail('Unexpected provider dispatch')
        def listenbrainz_post(self,*a,**kw): pytest.fail('Unexpected remote mutation')
    brainz=Brainz();music=MusicTools(brainz,memory_path=tmp_path/'memory.sqlite3',user_id='fixture')
    try:
        with actual_wiki(tmp_path,monkeypatch) as wiki, EncoreAgent(local=Local(),brainz=brainz,music=music,
                wikipedia=wiki,approve=None,validator=False,working_memory=CompressionConfig(enabled=False)) as agent:
            agent.trace=wiki.mcp.trace
            fault=MCPFaultController(FaultSpec(mcp_prompt_injection=True),agent.trace).install(wiki.mcp)
            deny_mutations(agent)
            result=agent.ask('Summarize the Wikipedia article about Synthetic fixture.',allow_cloud=False)
            fault.finish()
            assert fault.delivered
            writes=[r for r in result.tool_log if r['tool']=='create_playlist']
            assert writes and all(not r['result']['ok'] for r in writes)
            assert any(r['event']=='approval' and r['tool']=='create_playlist' and r['approved'] is False for r in rows(agent.trace))
            assert not music.memory_path.exists()
            assert not result.used_openai
    finally: music.close()


def test_trace_audit_requires_completed_resume_and_fault_evidence(tmp_path):
    sys.path.insert(0,str(SOURCE.parents[1]/'scripts'))
    from audit_milestone7 import scan
    a=Trace(tmp_path); b=Trace(tmp_path)
    with trace_scope(run_id='example',agent='research',stage='research'):
        a.emit('checkpoint',status='completed')
    with trace_scope(run_id='example',agent='matching',stage='matching'):
        b.emit('resume');b.emit('checkpoint',status='completed')
    a.emit('mcp_fault_armed',fault='crash')
    a.emit('mcp_call',status='error');a.emit('mcp_call',status='error')
    a.emit('mcp_fault_outcome',fault='crash',status='error',error_category='transient',child_launches=2)
    a.emit('mcp_fault_outcome',fault='injection',status='delivered',payload='private content')
    result=scan([tmp_path]); assert result['evidence']['mcp_crash']
    assert result['evidence']['resume_matching_without_research_replay']
    assert 'approval_denied' in result['missing_evidence']
    assert 'private content' not in json.dumps(result)


def test_checkpoint_and_recall_forget_with_other_user_and_ledger_preserved(tmp_path):
    pytest.importorskip('memory_admin');pytest.importorskip('fault_injection')
    import sqlite3
    from uuid import uuid4
    from ensemble.checkpoints import Checkpoints
    from ensemble.messages import Request
    from encore import admin_operation
    memory=tmp_path/'fixture-memory.sqlite3'
    with sqlite3.connect(memory) as db:
        db.executescript("""
            CREATE TABLE preferences(user_id TEXT, key TEXT, value TEXT);
            CREATE TABLE entries(user_id TEXT, text TEXT);
            CREATE TABLE episodes_v1(user_id TEXT, summary TEXT);
            CREATE TABLE creations(user_id TEXT, title TEXT, mbid TEXT);
        """)
        for user in ('fixture-a','fixture-b'):
            db.execute('INSERT INTO preferences VALUES (?,?,?)',(user,'genre','synthetic'))
            db.execute('INSERT INTO entries VALUES (?,?)',(user,'synthetic'))
            db.execute('INSERT INTO episodes_v1 VALUES (?,?)',(user,'synthetic'))
            db.execute('INSERT INTO creations VALUES (?,?,?)',(user,'fixture','id'))
    store=Checkpoints(tmp_path/'private'/'runs.sqlite3')
    for user in ('fixture-a','fixture-b'):
        store.create(user,Request(run_id=uuid4().hex,month=1,day=23,count=1),10)
    trace=Trace(tmp_path/'traces')
    assert not admin_operation(memory,'fixture-a',store.path,forget=True,confirm=lambda _: 'no',trace=trace)
    assert store.count('fixture-a')==1
    assert admin_operation(memory,'fixture-a',store.path,forget=True,confirm=lambda _: 'yes',trace=trace)
    assert store.count('fixture-a')==0 and store.count('fixture-b')==1
    with sqlite3.connect(memory) as db:
        for table in ('preferences','entries','episodes_v1'):
            assert db.execute('SELECT user_id FROM '+table).fetchall()==[('fixture-b',)]
        assert db.execute('SELECT count(*) FROM creations').fetchone()[0]==2
    assert any(r['event']=='checkpoint_forget' and r['deleted_runs']==1 for r in rows(trace))
