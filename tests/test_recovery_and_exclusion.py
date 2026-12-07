"""0I-D: bounded recovery and fail-closed final evidence checks. No network."""
import ast
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/code'))
from execution import AgentResult, LoopContext, RunStatus
from react_loop import ReActLoop
from recovery_evidence import RecoveryEvidence
from recent_exclusion import CHECK, certificates, enforce, requested_count
from listening_history import WINDOW_SECONDS, check_candidates

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
C = '33333333-3333-4333-8333-333333333333'
ACCOUNT = 'fixture-user'
NOW = 1800000000
RECORDS = [{'mbid': A, 'title': 'Tune A', 'artist': 'Artist A'},
           {'mbid': B, 'title': 'Tune B', 'artist': 'Artist B'},
           {'mbid': C, 'title': 'Tune C', 'artist': 'Artist C'}]
READ = 'listenbrainz_recent_listens'
ARGS = {'username': ACCOUNT, 'count': 5}
SUCCESS = {'ok': True, 'data': {'username': ACCOUNT, 'listens': []}}
TRANSIENT = {'ok': False, 'error_category': 'transient', 'error': 'Timeout',
             'error_details': {'operation': 'read', 'service': 'ListenBrainz'}}


def row(tool, args, result):
    return {'tool': tool, 'arguments': args, 'result': result}


def verify(records=RECORDS):
    return row('verify_recordings', {'recording_mbids': [r['mbid'] for r in records]},
               {'ok': True, 'data': {'recordings': records}})


def check(candidates=RECORDS, *, account=ACCOUNT, complete=True, statuses=None):
    return row(CHECK, {'candidates': candidates}, {'ok': True, 'data': {
        'username': account, 'window_complete': complete, 'from_ts': NOW-WINDOW_SECONDS,
        'to_ts': NOW, 'checks': [{'mbid': r['mbid'], 'status': (statuses or {}).get(r['mbid'], 'not_found_in_scrobbles')} for r in candidates]}})


def result(log, sources=None, **kwargs):
    return AgentResult('Untrusted draft: unsupported recommendation', 3, tool_log=log,
                       sources=[A, B] if sources is None else sources, **kwargs)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv('LISTENBRAINZ_USER', ACCOUNT)


class Trace:
    def __init__(self):
        self.events = []
    def emit(self, event, **fields):
        self.events.append((event, fields))


def call(name, args):
    return {'message': {'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


def run(actions, results, *, cacheable=()):
    trace = Trace()
    replies = iter([call(n, a) for n, a in actions] + [call('final_answer', {
        'status': 'answered', 'answer': 'A response', 'confidence': 'high', 'sources': []})])
    pending = iter(results)
    context = LoopContext(messages=[], tools=[{'name': n} for n in dict.fromkeys(n for n, a in actions)],
        chat=lambda *a, **kw: next(replies), execute_tool=lambda *a: next(pending),
        trace=trace, cacheable_tools=frozenset(cacheable))
    return ReActLoop().run(context), trace.events


def test_same_read_recovers_in_real_loop():
    r, events = run([(READ, ARGS), (READ, ARGS)], [TRANSIENT, SUCCESS])
    assert r.status == RunStatus.ANSWERED and r.confidence == 'high'
    assert not r.tool_log[0]['result']['ok']
    assert any(event == 'confidence_recovery' for event, fields in events)


def test_third_attempt_with_new_evidence_is_progress():
    r, _ = run([(READ, ARGS)] * 3, [TRANSIENT, TRANSIENT, SUCCESS])
    assert r.status == RunStatus.ANSWERED and r.steps == 4


def test_wrong_scope_does_not_recover_in_real_loop():
    r, _ = run([(READ, ARGS), (READ, {**ARGS, 'count': 4})], [TRANSIENT, SUCCESS])
    assert r.status == RunStatus.LOW_CONFIDENCE


def test_configured_sentinel_recovery():
    bad = {'ok': False, 'error_category': 'resource', 'error': '404',
           'error_details': {'operation': 'read', 'status_code': 404}}
    r, _ = run([(READ, {**ARGS, 'username': 'LISTENBRAINZ_USER'}), (READ, ARGS)], [bad, SUCCESS])
    assert r.status == RunStatus.ANSWERED


@pytest.mark.parametrize('kind', ['input', 'fatal', 'resource'])
def test_unrelated_errors_remain_sticky(kind):
    ledger = RecoveryEvidence()
    ledger.observe(READ, ARGS, {**TRANSIENT, 'error_category': kind})
    assert not ledger.observe(READ, ARGS, SUCCESS)
    assert ledger.unresolved


@pytest.mark.parametrize('change', ['different_account','wrong_result_account','different_tool','cache','unavailable','no_data','unknown_write','missing_details'])
def test_insufficient_recovery_evidence(change):
    ledger = RecoveryEvidence()
    args, data, tool, cached = ARGS, SUCCESS, READ, False
    error = TRANSIENT
    if change == 'different_account': args = {**ARGS, 'username': 'other'}
    if change == 'wrong_result_account': data = {'ok': True, 'data': {'username': 'other', 'listens': []}}
    if change == 'different_tool': tool = 'listenbrainz_top_artists'
    if change == 'cache': cached = True
    if change == 'unavailable': data = {'ok': True, 'data': {'username': ACCOUNT, 'available': False}}
    if change == 'no_data': data = {'ok': True, 'data': {}}
    if change == 'unknown_write': error = {**TRANSIENT, 'error_details': {'operation': 'read', 'outcome_unknown': True}}
    if change == 'missing_details': error = {'ok': False, 'error_category': 'transient'}
    ledger.observe(READ, ARGS, error)
    assert not ledger.observe(tool, args, data, cache_hit=cached)
    assert ledger.unresolved


def test_recovery_keeps_other_errors():
    ledger = RecoveryEvidence()
    ledger.observe(READ, ARGS, TRANSIENT)
    ledger.observe(READ, {**ARGS, 'count': 2}, TRANSIENT)
    assert ledger.observe(READ, ARGS, SUCCESS)
    assert ledger.unresolved


@pytest.mark.parametrize('prompt,count', [
    ('Find five swing jazz recordings that I have not played in the last seven days.', 5),
    ("Recommend 3 tracks I haven’t listened to in the past 7 days", 3),
    ('Find tracks I have not played in the last seven days', 5),
    ('Find 50 recordings I have not played in the last seven days', 50),
    ('Show my recent listens', None),
    ('Find five recordings I played in the past seven days', None),
    ('Find songs I have not played in the last month', None),
    ('What is my listen count?', None),
])
def test_explicit_request_recognition(prompt, count):
    assert requested_count(prompt) == count


def test_complete_selection_replaces_all_draft_text():
    trace = Trace()
    r = enforce(result([verify(), check()]), 2, trace=trace)
    assert r.status == RunStatus.ANSWERED and r.confidence == 'medium'
    assert 'Tune A' in r.answer and 'Tune B' in r.answer and 'Tune C' not in r.answer
    assert 'Untrusted draft' not in r.answer
    assert 'not actual playback' in r.answer
    assert r.sources == [f'https://musicbrainz.org/recording/{A}', f'https://musicbrainz.org/recording/{B}']
    assert trace.events[-1][0] == 'recent_exclusion_gate'


@pytest.mark.parametrize('log', [[], [verify()], [check()], [check(), verify()],
    [verify(), check(complete=False)], [verify(), check(account='other')],
    [verify(), check(statuses={A:'recent_match', B:'unknown'})],
    [verify(), check(), check(complete=False)],
    [verify(), check(), row(CHECK, {'candidates': RECORDS}, TRANSIENT)],
    [verify(), check([{**r, 'title':'Wrong title'} for r in RECORDS])],
    [row('musicbrainz_search_recordings', {}, {'ok':True,'data':{'recordings':RECORDS}}), check()],
])
def test_uncertified_draft_is_withheld(log):
    r = enforce(result(log), 2)
    assert r.status == RunStatus.LOW_CONFIDENCE and r.sources == []
    assert 'Untrusted draft' not in r.answer
    assert 'cannot certify' in r.answer


def test_partial_omits_recent_and_unknown_ids():
    r = enforce(result([verify(), check(statuses={B:'recent_match'})], [A, B, '44444444-4444-4444-8444-444444444444']), 2)
    assert r.status == RunStatus.LOW_CONFIDENCE
    assert 'Tune A' in r.answer and 'Tune B' not in r.answer
    assert len(r.sources) == 1


def test_exact_requested_verification_ids_and_window():
    v = verify(); v['arguments']['recording_mbids'] = [A]
    ch = check(); ch['result']['data']['from_ts'] += 1
    assert certificates([v, ch], ACCOUNT) == {}
    assert set(certificates([v, check()], ACCOUNT)) == {A}


def test_sources_required_and_duplicates_do_not_fill_count():
    assert enforce(result([verify(), check()], []), 2).status == RunStatus.LOW_CONFIDENCE
    r = enforce(result([verify(), check()], [A, A]), 2)
    assert len(r.sources) == 1 and r.status == RunStatus.LOW_CONFIDENCE


def test_no_upgrade_of_explicit_low_confidence():
    r = enforce(result([verify(), check()], status=RunStatus.LOW_CONFIDENCE, confidence='low'), 2)
    assert r.status == RunStatus.LOW_CONFIDENCE


@pytest.mark.parametrize('status', [RunStatus.STUCK, RunStatus.BUDGET_EXCEEDED, RunStatus.POLICY_HALT])
def test_non_answer_terminal_status_unchanged(status):
    r = result([verify(), check()], status=status)
    before = r.final_answer
    assert enforce(r, 2).final_answer == before


def test_uncertain_write_preserved():
    error = {'ok': False, 'error_details': {'outcome_unknown': True}}
    r = result([row('create_playlist', {}, error)], status=RunStatus.LOW_CONFIDENCE)
    before = r.final_answer
    assert enforce(r, 2).final_answer == before


def test_real_history_scan_then_gate():
    def fetch(params):
        return {'payload': {'listens': [{'listened_at':NOW-1, 'track_metadata': {
            'track_name':'Tune B','artist_name':'Artist B'}}]}}
    evidence = check_candidates(fetch, RECORDS, now=NOW)
    ch = row(CHECK, {'candidates':RECORDS}, {'ok':True,'data':{'username':ACCOUNT, **evidence}})
    r = enforce(result([verify(), ch]), 2)
    assert r.status == RunStatus.LOW_CONFIDENCE and 'Tune B' not in r.answer
    assert 'Tune A' in r.answer


@pytest.mark.parametrize('name', ['agent.py','react_loop.py','recovery_evidence.py','recent_exclusion.py'])
def test_changed_modules_do_not_import_regex(name):
    tree = ast.parse((ROOT/'src/code'/name).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(n.name.split('.')[0] in ('re','regex') for n in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or '').split('.')[0] not in ('re','regex')
