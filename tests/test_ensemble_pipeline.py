"""Milestone 6A infrastructure tests; no model, network, or account writes."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4
import multiprocessing
import os
import sys

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from ensemble.checkpoints import CheckpointError, Checkpoints
from ensemble.messages import (Action, CurationMessage, HistoricalEvent,
                               MatchingMessage, RecordingMatch, Request, ResearchMessage, TasteEvidence)
from ensemble.pipeline import Pipeline

ARTIST = UUID('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
RECORDING = UUID('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
EVENT = HistoricalEvent(artist='Fixture Artist', event_date=date(1930, 1, 23),
                        kind='births', source_url='https://en.wikipedia.org/wiki/Fixture_Artist')

class Trace:
    def __init__(self): self.events = []
    def emit(self, event, **fields): self.events.append((event, fields))

class Registry:
    def __init__(self): self.calls = []; self.writable = False
    def metadata(self, name): return SimpleNamespace(read_only=not self.writable)
    def execute_tool(self, name, arguments):
        self.calls.append(name)
        return {'ok': True, 'data': {'fixture': True}}

class FakeAgent:
    def __init__(self, stage, *, fail=False, kill=False, action=None, bad=False):
        self.stage, self.fail, self.kill, self.action, self.bad = stage, fail, kill, action, bad
        self.starts = 0
    def start(self, message):
        self.starts += 1
        return {'request': message.request, 'seen': 0}
    def choose(self, state):
        if state['seen'] or self.stage == 'curation': return None
        name = self.action or {'research':'wikipedia_summary', 'matching':'musicbrainz_lookup_recording'}[self.stage]
        return Action(tool=name, arguments={})
    def observe(self, state, action, result):
        if self.kill: os._exit(73)
        if self.fail: raise RuntimeError('synthetic provider failure')
        state['seen'] += 1
    def finish(self, state):
        req = state['request']
        if self.fail: raise RuntimeError('synthetic finish failure')
        if self.stage == 'research':
            return ResearchMessage(run_id=req.run_id, events=(EVENT,))
        if self.stage == 'matching':
            return MatchingMessage(run_id=req.run_id, matches=(RecordingMatch(
                event=EVENT.model_copy(update={'artist':'Unknown'}) if self.bad else EVENT,
                artist_mbid=ARTIST, recording_mbid=RECORDING, title='Fixture Song', credit='Fixture Artist'),))
        return CurationMessage(run_id=req.run_id,
            recording_mbids=(uuid4() if self.bad else RECORDING,),
            personalization='applied' if req.personalized else 'not_requested',
            taste=(TasteEvidence(recording_mbid=RECORDING,kind='direct'),) if req.personalized else ())


def make(path, **overrides):
    agents = {s: FakeAgent(s) for s in ('research','matching','curation')}
    agents.update(overrides)
    registry, trace = Registry(), Trace()
    return Pipeline(store=Checkpoints(path), registry=registry, agents=agents, trace=trace)


def request(**kwargs):
    return Request(run_id=uuid4().hex, month=1, day=23, count=1, **kwargs)


def test_happy_and_resume_completed(tmp_path):
    p = make(tmp_path/'private'/'runs.db'); req = request()
    result = p.start('user', req, max_steps=5)
    assert result.status == 'answered' and result.steps == 5
    assert result.completed == ('research','matching','curation')
    assert p.registry.calls == ['wikipedia_summary','musicbrainz_lookup_recording']
    assert p.resume('user',req.run_id).steps == 5
    assert len(p.registry.calls) == 2
    assert sum(event == 'checkpoint' for event, _ in p.trace.events) == 3
    assert sum(event == 'agent_msg' and f.get('direction') == 'send' for event,f in p.trace.events) == 3
    assert 'Fixture Artist' not in str(p.trace.events)


def test_required_failure_resume_no_replay(tmp_path):
    path = tmp_path/'private'/'runs.db'; req = request()
    p = make(path, matching=FakeAgent('matching', fail=True))
    result = p.start('user',req,max_steps=10)
    assert result.status == 'stuck' and result.completed == ('research',) and result.steps == 3
    p2 = make(path)
    result = p2.resume('user',req.run_id)
    assert result.status == 'answered' and result.steps == 6
    assert p2.agents['research'].starts == 0
    assert p2.registry.calls == ['musicbrainz_lookup_recording']


def crash_worker(path, req_json):
    p = make(path, matching=FakeAgent('matching',kill=True))
    p.start('user',Request.model_validate_json(req_json),max_steps=10)


def test_actual_process_death_and_resume(tmp_path):
    path = tmp_path/'private'/'runs.db'; req = request()
    proc = multiprocessing.get_context('spawn').Process(target=crash_worker,args=(path,req.model_dump_json()))
    proc.start(); proc.join(10)
    if proc.is_alive(): proc.kill(); proc.join(); pytest.fail('child did not exit')
    assert proc.exitcode == 73
    p = make(path)
    assert p.store.load('user',req.run_id)[2] == 3
    result = p.resume('user',req.run_id)
    assert result.status == 'answered' and result.steps == 6
    assert p.agents['research'].starts == 0
    assert p.registry.calls == ['musicbrainz_lookup_recording']


def test_budget_persistent_across_resume(tmp_path):
    p = make(tmp_path/'private'/'runs.db'); req = request()
    result = p.start('user',req,max_steps=3)
    assert result.status == 'budget_exceeded' and result.completed == ('research',)
    assert p.resume('user',req.run_id).steps == 3
    assert p.resume('user',req.run_id).status == 'budget_exceeded'
    assert len(p.registry.calls) == 2


def test_optional_failure_fallback(tmp_path):
    p = make(tmp_path/'private'/'runs.db',curation=FakeAgent('curation',fail=True)); req=request(personalized=True)
    result = p.start('user',req)
    assert result.status == 'answered_low_confidence'
    assert result.messages['curation'].recording_mbids == (RECORDING,)
    assert result.messages['curation'].personalization == 'unavailable'
    assert p.resume('user',req.run_id).status == 'answered_low_confidence'


def test_bad_matching_rejected(tmp_path):
    p=make(tmp_path/'private'/'runs.db',matching=FakeAgent('matching',bad=True)); req=request()
    assert p.start('user',req).completed == ('research',)
    assert any(e=='agent_msg' and f['status']=='rejected' for e,f in p.trace.events)


def test_bad_curation_rejected_and_degraded(tmp_path):
    p=make(tmp_path/'private'/'runs.db',curation=FakeAgent('curation',bad=True))
    result=p.start('user',request())
    assert result.status=='answered_low_confidence'
    assert result.messages['curation'].recording_mbids==(RECORDING,)


@pytest.mark.parametrize('action,writable', [('create_playlist',False),('musicbrainz_lookup_recording',False),('wikipedia_summary',True)])
def test_tool_policy(tmp_path,action,writable):
    p=make(tmp_path/'private'/'runs.db',research=FakeAgent('research',action=action))
    p.registry.writable=writable
    assert p.start('user',request()).status=='policy_halt'
    assert p.registry.calls==[]


def test_scope_and_forget(tmp_path):
    p=make(tmp_path/'private'/'runs.db'); req=request(); other=request()
    p.start('user',req); p.start('other',other)
    with pytest.raises(CheckpointError): p.resume('other',req.run_id)
    assert p.store.forget('user')==1
    with pytest.raises(CheckpointError): p.resume('user',req.run_id)
    assert p.resume('other',other.run_id).status=='answered'


def test_malformed_checkpoint(tmp_path):
    p=make(tmp_path/'private'/'runs.db'); req=request()
    p.store.create('user',req,10)
    p.store.save('user',req.run_id,'research','{"stage":"research","events":[]}')
    assert p.resume('user',req.run_id).status=='stuck'
    assert p.registry.calls==[]


def test_exclusive_lock(tmp_path):
    p=make(tmp_path/'private'/'runs.db')
    with p.store.exclusive():
        with pytest.raises(CheckpointError): p.start('user',request())


def test_invalid_date_and_version():
    with pytest.raises(ValidationError): Request(run_id=uuid4().hex,month=2,day=30,count=1)
    with pytest.raises(ValidationError): ResearchMessage(run_id=uuid4().hex,version=2,events=())


def test_file_permissions(tmp_path):
    path=tmp_path/'private'/'runs.db'; p=make(path)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    unsafe=tmp_path/'unsafe'; unsafe.mkdir(mode=0o755)
    with pytest.raises(CheckpointError): Checkpoints(unsafe/'runs.db')
