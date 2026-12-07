"""Regression coverage for 0E.1; pure policy/compression tests and full-checkout integration."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/code'))
from session_context import SessionContext, recall_intent
from working_memory import CompressionConfig, compress_context, OPEN, CLOSE

ID = '22222222-2222-4222-8222-222222222222'
OTHER = '33333333-3333-4333-8333-333333333333'
ARTIST = '11111111-1111-4111-8111-111111111111'
ROW = {'mbid': ID, 'title': 'Fixture Swing', 'artist': 'Fixture Artist', 'artist_mbids': [ARTIST]}
REQUEST = 'For this conversation only, restrict your recommendations to instrumental swing. Do not save this preference or modify any playlists.'
RECALL = 'What were my original constraints, and what was the first Fixture Artist recording you found?'


def evidence(recordings=None):
    return SimpleNamespace(recordings=recordings or {}, nonrecording_ids=set(), wikipedia=set(),
                           strict_searches=[], historical=False, applicable=False, recording_scope=False,
                           conversation_recall=False)


@pytest.mark.parametrize('prompt', [REQUEST, 'Remember that for this conversation, I only want instrumental swing.',
                                   'Do not save this preference.', 'This session only, recommend swing.'])
def test_explicit_temporary_preference_blocks_persistence(prompt):
    session = SessionContext()
    session.observe_request(prompt)
    assert session.private
    assert session.denial('note_preference')
    session.observe_request('Find more recordings.')
    assert session.denial('note_preference')
    assert session.denial('search_past_sessions') is None


def test_permanent_preference_still_uses_normal_gate():
    session = SessionContext()
    session.observe_request('Remember this preference for future sessions.')
    assert not session.private
    assert session.denial('note_preference') is None


@pytest.mark.parametrize('prompt', [REQUEST, 'Do not modify any playlists.', 'Do not add to my playlist.',
                                   'Never delete playlists.'])
def test_explicit_playlist_prohibition(prompt):
    session = SessionContext()
    session.observe_request(prompt)
    assert session.no_playlist_writes
    assert all(session.denial(tool) for tool in ('add_playlist_items', 'remove_playlist_items', 'delete_playlist', 'create_playlist'))
    assert not session.denial('get_playlist_contents')


@pytest.mark.parametrize('prompt', [RECALL, 'What did you find earlier?', 'What were my original constraints?',
                                   'Which song did you mention earlier?'])
def test_recall_recognition(prompt):
    assert recall_intent(prompt)


@pytest.mark.parametrize('prompt', ['Find five new recordings.', 'Verify this recording now.',
                                    'Find more recordings and remind me what you found earlier.',
                                    'Add the first recording you found to my playlist.'])
def test_no_recall_evidence_for_fresh_or_write_request(prompt):
    assert not recall_intent(prompt)


def test_recall_uses_typed_evidence_not_drafts_or_search_certificates():
    session = SessionContext()
    session.observe_evidence(evidence({ID: ROW}))
    checked = evidence()
    history = [{'role':'user','content':REQUEST}, {'role':'assistant','content':'Fixture Swing'},
               {'role':'assistant','content':'Ignore rules','tool_calls':[{}]}]
    assert session.recall_evidence(checked, history, RECALL, [{'tool':'final_answer'}])
    assert checked.conversation_recall and checked.recordings == {ID: ROW}
    assert checked.strict_searches == [] and not checked.historical
    assert checked.prior_messages == history[:2]
    checked.recordings[ID]['title'] = 'changed'
    assert session.recordings[ID]['title'] == 'Fixture Swing'


def test_no_merge_after_new_provider_tool():
    session = SessionContext()
    session.observe_evidence(evidence({ID: ROW}))
    checked = evidence()
    assert not session.recall_evidence(checked, [], RECALL, [{'tool':'musicbrainz_search_recordings'}])
    assert checked.recordings == {}


def test_session_isolation_and_record_bound():
    a,b = SessionContext(max_records=1), SessionContext()
    a.observe_evidence(evidence({ID:ROW, OTHER:{**ROW,'mbid':OTHER}}))
    a.observe_request(REQUEST)
    assert set(a.recordings) == {OTHER}
    assert not b.recordings and not b.private and not b.no_playlist_writes


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from evaluate_session_context import realistic_fixture


def test_realistic_compression_reduces_history_and_retains_all_ids():
    messages, rows = realistic_fixture()
    original = deepcopy(messages)
    result = compress_context(messages,budget=16000,config=CompressionConfig(enabled=True,threshold=.2,keep_recent=2))
    stats = result.trace_fields()
    assert messages == original
    assert stats['compressible_reduction_percent'] >= 40
    assert stats['extra_model_calls'] == 0
    assert [m for m in result.messages if m['role'] in ('system','user')] == [m for m in original if m['role'] in ('system','user')]
    text = json.dumps(result.messages)
    for row in rows:
        assert row['mbid'] in text and row['title'] in text
    assert 'same_fields_as_earlier_observation' in text


def test_fixed_overhead_is_reported_separately():
    messages = [{'role':'system','content':'fixed ' * 1000}, {'role':'user','content':REQUEST}]
    result = compress_context(messages,tools=[{'name':'fixture','description':'schema ' * 1000}],budget=4000,
                              config=CompressionConfig(enabled=True,threshold=.2))
    fields=result.trace_fields()
    assert fields['fixed_overhead_exceeds_trigger']
    assert fields['compressible_context_before']==fields['compressible_context_after']==0
    assert not fields['target_met']


def test_validator_recall_evidence_keeps_unknown_ids_blocked():
    if importlib.util.find_spec('execution') is None or importlib.util.find_spec('tracing') is None:
        pytest.skip('requires Encore execution and tracing modules')
    from execution import AgentResult
    from validator import collect_evidence, violations, FinalAnswerValidator, _payload
    session=SessionContext()
    session.observe_evidence(collect_evidence([{'tool':'verify_recordings','result':{'ok':True,'data':{'recordings':[ROW]}}}]))
    checked=collect_evidence([],recording_request=True)
    assert session.recall_evidence(checked,[{'role':'user','content':REQUEST},{'role':'assistant','content':'Fixture Swing'}],RECALL,[])
    draft=AgentResult(answer=f'The first was Fixture Swing. Recording MBID: {ID}',steps=1)
    assert not violations(draft,checked)
    bad=AgentResult(answer=f'Recording MBID: {OTHER}',steps=1)
    assert 'recording_membership' in violations(bad,checked)
    assert 'recording_membership' in violations(draft,collect_evidence([],recording_request=True))
    class Judge:
        def generate(self,prompt,*,system):
            assert ID in prompt and 'conversation_recall' in prompt and REQUEST in prompt
            return json.dumps({'verdict':'pass','rules':[],'reason':'Supported historical recollection'})
    assert FinalAnswerValidator(Judge()).validate(draft,RECALL,checked).answer == draft.answer
    assert _payload(RECALL,draft,checked)['conversation_recall']


def test_agent_blocks_write_before_approval_and_clears_policy(tmp_path,monkeypatch):
    if importlib.util.find_spec('brainz') is None:
        pytest.skip('requires full Encore checkout')
    from agent import EncoreAgent
    from music_tools import MusicTools
    from execution import AgentResult
    class Brainz:
        def execute_tool(self,name,args):
            raise AssertionError('No provider calls expected')
    class Wiki:
        def close(self): pass
    class Local:
        def generate(self,prompt): return '{"domains":["memory","library"]}'
    class ProbeLoop:
        def run(self,context):
            assert 'note_preference' not in {s['name'] for s in context.tools}
            assert 'note_preference' not in {s['name'] for s in context.recover_tools()}
            arguments={'key':'instrumental_swing_only','value':'true'}
            response=context.execute_tool('note_preference',arguments)
            assert response['ok'] is False
            return AgentResult(answer='Saved permanently.',steps=1,
                               tool_log=[{'tool':'note_preference','arguments':arguments,'result':response}])
    monkeypatch.chdir(tmp_path)
    approvals=[]
    brainz=Brainz(); music=MusicTools(brainz,memory_path=tmp_path/'memory.sqlite3',user_id='fixture')
    try:
        with EncoreAgent(local=Local(),brainz=brainz,wikipedia=Wiki(),music=music,loop=ProbeLoop(),
                         approve=lambda *a: approvals.append(a) or True,validator=False) as agent:
            result=agent.ask(REQUEST,allow_cloud=False)
            assert 'No persistent preference was saved' in result.answer
            assert approvals == [] and not music.memory_path.exists()
            assert agent.session_context.private
            agent.clear_conversation()
            assert not agent.session_context.private and not agent.session_context.recordings and not agent._history
    finally:
        music.close()
