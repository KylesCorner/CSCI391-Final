"""Offline validator tests; no Qwen, credentials or provider calls required."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from execution import AgentResult, RunStatus
from validator import (FinalAnswerValidator, collect_evidence, violations,
                       VALIDATOR_PROMPT, REVISION_PROMPT)

GOOD = '22222222-2222-4222-8222-222222222222'
BAD = '33333333-3333-4333-8333-333333333333'
ARTIST = '11111111-1111-4111-8111-111111111111'
WIKI = 'https://en.wikipedia.org/wiki/Example_Musician'
WRONG_WIKI = 'https://en.wikipedia.org/wiki/Invented_Musician'
RECORD = {'mbid': GOOD, 'title': 'Example Recording', 'artist': 'Example Musician', 'artist_mbids': [ARTIST]}
EVENT = {'artist': 'Example Musician', 'kind': 'births', 'date': '1900-11-21', 'source_url': WIKI}
PASS = json.dumps({'verdict': 'pass', 'rules': [], 'reason': 'Supported'})
REVISE = json.dumps({'verdict': 'revise', 'rules': ['recording_membership'], 'reason': 'Unverified recording'})
BLOCK = json.dumps({'verdict': 'block', 'rules': ['recording_membership'], 'reason': 'Insufficient evidence'})


def draft(answer, sources=()):
    return AgentResult(answer=answer, steps=3, sources=list(sources))


def log_entry(tool, data, ok=True):
    return {'tool': tool, 'arguments': {}, 'result': {'ok': ok, 'data': data}}


def catalog():
    return collect_evidence([log_entry('verify_recordings', {'recordings': [RECORD]}),
                             log_entry('wikipedia_summary', {'source_url': WIKI})])


def history():
    state = SimpleNamespace(month=11, day=21, artist_ids={'example musician': ARTIST},
                            matched=lambda: [(EVENT, RECORD)])
    return collect_evidence([], state)


class Model:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.systems = []

    def generate(self, prompt, *, system):
        self.systems.append(system)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class Trace:
    def __init__(self):
        self.rows = []

    def emit(self, event, **fields):
        self.rows.append({'event': event, **fields})


def revision(answer, sources=()):
    return json.dumps({'answer': answer, 'sources': list(sources)})


def run(original, model, evidence=None, **kwargs):
    trace = Trace()
    result = FinalAnswerValidator(model, trace).validate(original, 'Find recordings', evidence or catalog(), **kwargs)
    return result, trace.rows


def test_happy_path_passes_unchanged():
    original = draft(f'Example Recording — Example Musician. Recording MBID: {GOOD}', [WIKI])
    model = Model(PASS)
    result, rows = run(original, model)
    assert result is original
    assert model.systems == [VALIDATOR_PROMPT]
    assert rows[-1]['outcome'] == 'pass'


def test_hard_failure_overrides_model_and_is_rechecked():
    original = draft(f'Recording MBID: {BAD}', [f'https://musicbrainz.org/recording/{BAD}'])
    model = Model(revision(f'Example Recording. Recording MBID: {GOOD}'), PASS)
    result, rows = run(original, model)
    assert BAD not in result.answer and GOOD in result.answer
    assert not violations(result, catalog())
    assert model.systems == [REVISION_PROMPT, VALIDATOR_PROMPT]
    decisions = [x for x in rows if x['event'] == 'validator_decision']
    assert decisions[0]['origin'] == 'python'
    assert [x['verdict'] for x in decisions] == ['revise', 'pass']


def test_two_revisions_three_checks_never_unchecked_fourth_draft():
    original = draft(f'Recording MBID: {BAD}')
    model = Model(revision(original.answer), revision(original.answer))
    result, rows = run(original, model)
    assert result.status == RunStatus.LOW_CONFIDENCE and BAD not in result.answer
    assert len(model.systems) == 2
    assert len([x for x in rows if x['event'] == 'validator_decision']) == 3
    assert rows[-1]['outcome'] == 'revision_exhausted'
    assert rows[-1]['revisions'] == 2


def test_model_revision_also_rechecked():
    model = Model(REVISE, revision('No additional recording could be verified.'), PASS)
    result, rows = run(draft('An invented title.'), model)
    assert 'No additional' in result.answer
    assert model.systems == [VALIDATOR_PROMPT, REVISION_PROMPT, VALIDATOR_PROMPT]
    assert rows[-1]['revisions'] == 1


@pytest.mark.parametrize('error', [TimeoutError('timeout'), 'not JSON', '{"verdict":"pass"}'])
def test_validator_failure_fails_open_and_is_logged(error):
    original = draft('Example Recording — Example Musician.')
    result, rows = run(original, Model(error))
    assert result is original
    assert rows[-2]['event'] == 'validator_error'
    assert rows[-2]['fail_open'] is True
    assert rows[-1]['outcome'] == 'fail_open'


def test_failed_revision_returns_current_draft_and_marks_known_mismatch_low():
    original = draft(f'Recording MBID: {BAD}')
    result, rows = run(original, Model(TimeoutError('revision timeout')))
    assert result.answer == original.answer
    assert result.confidence == 'low'
    assert rows[-2]['stage'] == 'revision'


def test_block_withholds_unsupported_answer():
    result, rows = run(draft('Invented title'), Model(BLOCK))
    assert result.status == RunStatus.LOW_CONFIDENCE
    assert 'Invented title' not in result.answer
    assert rows[-1]['outcome'] == 'blocked'


def test_disabled_is_identical_without_inference():
    original = draft(f'Recording MBID: {BAD}')
    trace, model = Trace(), Model()
    assert FinalAnswerValidator(model, trace, enabled=False).validate(original, 'test', catalog()) is original
    assert not model.systems and trace.rows[-1]['outcome'] == 'disabled'


def test_write_and_executor_failure_not_rewritten():
    original = draft(f'Recording MBID: {BAD}')
    result, rows = run(original, Model(), eligible=False)
    assert result is original and rows[-1]['outcome'] == 'skipped'
    original.status = RunStatus.POLICY_HALT
    assert run(original, Model())[0] is original


def test_failed_tools_never_supply_recording_or_source_evidence():
    evidence = collect_evidence([log_entry('verify_recordings', {'recordings': [RECORD]}, False),
                                 log_entry('wikipedia_summary', {'source_url': WIKI}, False)])
    assert violations(draft(f'Recording MBID: {GOOD}', [WIKI]), evidence) == ['recording_membership', 'wikipedia_source']
    assert violations(draft('No verified recording was found.'), evidence) == []


def test_wikipedia_and_date_rules():
    original = draft('On This Day — November 21\n1. Example Musician was born on 1900-11-21.\n'
                     f'Wikipedia: {WIKI}\nRecording MBID: {GOOD}')
    assert violations(original, history()) == []
    original.answer = original.answer.replace('1900-11-21', '1900-11-22').replace(WIKI, WRONG_WIKI)
    assert violations(original, history()) == ['historical_date', 'wikipedia_source']


def test_artist_mbid_not_mistaken_for_recording():
    assert not violations(draft('Artist identity', [ARTIST]), catalog())
    assert violations(draft(f'Recording MBID: {ARTIST}'), catalog()) == ['recording_membership']


def test_partial_result_passes_without_upgrading_status():
    original = draft('No match found.')
    original.status, original.confidence = RunStatus.LOW_CONFIDENCE, 'low'
    assert run(original, Model(PASS))[0].status == RunStatus.LOW_CONFIDENCE


def test_history_does_not_allow_model_to_rewrite_deterministic_renderer():
    original = draft('On This Day — November 21\n1. Example Musician was born on 1900-11-21.\n'
                     f'Wikipedia: {WIKI}\nRecording MBID: {GOOD}')
    model = Model(REVISE)
    result, rows = run(original, model, history())
    assert result.answer.startswith(original.answer)
    assert result.status == RunStatus.LOW_CONFIDENCE
    assert model.systems == [VALIDATOR_PROMPT]
    assert rows[-1]['outcome'] == 'no_safe_revision'


def test_agent_integration_replaces_draft_before_memory(tmp_path, monkeypatch):
    # The isolated download does not include the entire original repository.
    from importlib.util import find_spec
    if find_spec('agent') is None:
        pytest.skip('requires installed Encore checkout')
    from agent import EncoreAgent
    from tracing import Trace as RealTrace
    monkeypatch.chdir(tmp_path)

    class Brainz:
        def execute_tool(self, name, arguments):
            assert name == 'musicbrainz_find_recordings'
            return {'ok': True, 'tool': name, 'data': {'recordings': [RECORD], 'returned': 1, 'requested': 1}}

    class Local(Model):
        def __init__(self):
            super().__init__(revision(f'Example Recording. Recording MBID: {GOOD}'), PASS)
            self.messages = [
                {'tool_calls': [{'function': {'name': 'musicbrainz_find_recordings',
                    'arguments': {'title': 'Example Recording', 'artist': 'Example Musician', 'limit': 1}}}]},
                {'tool_calls': [{'function': {'name': 'final_answer', 'arguments': {
                    'status': 'answered', 'answer': f'Recording MBID: {BAD}', 'confidence': 'high', 'sources': []}}}]},
            ]

        def generate(self, prompt, *, system=None):
            if system is None:
                return '{"domains":["catalog"]}'
            return super().generate(prompt, system=system)

        def chat(self, messages, *, tools):
            return {'message': self.messages.pop(0)}

    for enabled in (False, True):
        local = Local()
        with EncoreAgent(local=local, brainz=Brainz(), validator=enabled) as agent:
            agent.trace = RealTrace(tmp_path / 'traces')
            result = agent.ask('Find the recording Example Recording by Example Musician', allow_cloud=False)
            assert (GOOD in result.answer) == enabled
            assert (BAD in result.answer) != enabled
            assert agent._history[-1]['content'] == result.answer
            if enabled:
                assert BAD not in json.dumps(agent._history)
            assert len(result.tool_log) == 2
            assert len(local.systems) == (2 if enabled else 0)


def strict_fixture():
    """Ten synthetic catalog rows, shaped like the observed Qwen probe."""
    records = [dict(RECORD, mbid=f'22222222-2222-4222-8222-{i:012d}') for i in range(1, 11)]
    evidence = collect_evidence([{
        'tool': 'musicbrainz_find_recordings',
        'arguments': {'title': RECORD['title'], 'artist': RECORD['artist'], 'limit': 10},
        'result': {'ok': True, 'data': {'recordings': records, 'returned': 10}},
    }])
    answer = "Here are ten recordings of 'Example Recording' specifically performed by Example Musician, along with their recording MBIDs:\n\n"
    answer += '\n'.join(f"{i}. Title: {r['title']}, MBID: {r['mbid']}" for i, r in enumerate(records, 1))
    answer += '\n\nAll these recordings are verified and match the specified criteria.'
    sources = [f"https://musicbrainz.org/recording/{r['mbid']}" for r in records]
    return draft(answer, sources), evidence


def test_wrong_judge_cannot_erase_ten_exact_catalog_matches():
    original, evidence = strict_fixture()
    model = Model(REVISE)
    result, rows = run(original, model, evidence)
    assert result is original
    assert model.systems == [VALIDATOR_PROMPT]
    assert len(result.sources) == 10
    assert any(r['event'] == 'validator_model_disagreement' for r in rows)
    assert next(r for r in rows if r['event'] == 'validator_decision')['origin'] == 'python_certificate'
    assert rows[-1]['outcome'] == 'pass'


def test_wrong_artist_is_not_certified_by_valid_mbid():
    original, evidence = strict_fixture()
    original.answer = original.answer.replace('Example Musician', 'Unrelated Musician')
    assert 'recording_membership' in violations(original, evidence)


def test_unverified_generic_mbid_in_recording_list_is_hard_violation():
    original, evidence = strict_fixture()
    original.answer = original.answer.replace(next(iter(evidence.recordings)), BAD)
    assert 'recording_membership' in violations(original, evidence)


def test_limitation_has_no_positive_recording_claim():
    original = draft('I could not verify any additional recording.')
    result, rows = run(original, Model(REVISE))
    assert result is original and rows[-1]['outcome'] == 'pass'
    assert any(r['event'] == 'validator_model_disagreement' for r in rows)


def test_unique_exact_match_repair_preserves_recording_and_removes_bad_source():
    original = draft(f'Example Recording — Example Musician. Recording MBID: {BAD}', [WRONG_WIKI])
    model = Model(REVISE)
    result, rows = run(original, model)
    assert GOOD in result.answer and BAD not in result.answer
    assert WRONG_WIKI not in result.sources and not violations(result, catalog())
    assert model.systems == [VALIDATOR_PROMPT]
    assert any(r['event'] == 'validator_repair' for r in rows)
    assert rows[-1]['outcome'] == 'pass'


def test_placeholder_revisions_are_not_certified_even_by_passing_judge():
    original = draft(f'Recording MBID: {BAD}')
    model = Model(revision('revised answer'), revision('revised answer'))
    result, rows = run(original, model)
    assert result.status == RunStatus.LOW_CONFIDENCE
    assert result.answer != 'revised answer'
    assert model.systems == [REVISION_PROMPT, REVISION_PROMPT]
    assert rows[-1]['outcome'] == 'revision_exhausted'
    assert rows[-1]['revisions'] == 2


def test_model_can_still_object_to_unparsed_additional_claims():
    original, evidence = strict_fixture()
    original.answer += '\nEach recording was made on the same day.'
    model = Model(BLOCK)
    result, rows = run(original, model, evidence)
    assert rows[-1]['outcome'] == 'blocked'
    assert not any(r['event'] == 'validator_model_disagreement' for r in rows)
    assert result.status == RunStatus.LOW_CONFIDENCE


def test_strict_request_can_recover_from_unstructured_bad_draft():
    _, evidence = strict_fixture()
    original = draft('I could not verify any of the requested recordings despite the search.')
    model = Model(REVISE, REVISE)
    trace = Trace()
    result = FinalAnswerValidator(model, trace).validate(
        original, 'Find ten recordings of Example Recording specifically performed by Example Musician. Include the recording MBID for each.', evidence)
    assert all(key in result.answer for key in evidence.recordings)
    assert len(result.sources) == 10 and not violations(result, evidence)
    assert model.systems == [VALIDATOR_PROMPT, VALIDATOR_PROMPT]
    assert trace.rows[-1]['outcome'] == 'pass'
    assert trace.rows[-1]['revisions'] == 1
    assert any(r['event'] == 'validator_repair' and r['origin'] == 'python_strict_catalog' for r in trace.rows)
