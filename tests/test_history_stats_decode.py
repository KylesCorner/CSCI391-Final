"""Regression for the observed fatal ListenBrainz JSONDecodeError."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from history_preferences import HistoryPreferences, TOOL, STATISTICS_RANGES
from history_evidence import HistoryEvidence
from history_workflow import HistoryWorkflow
from history_diagnostics import history_report
from test_history_preferences import A, PROMPT, row, stats


def malformed(**details):
    return {'ok': False, 'tool': TOOL, 'error_category': 'fatal',
            'error_details': {'service': 'ListenBrainz', 'operation': 'read',
                              'exception_type': 'JSONDecodeError', 'attempt': 1,
                              **details}}


def test_malformed_all_time_then_monthly_success():
    p = HistoryPreferences('fixture')
    e = HistoryEvidence(1, 23, preferences=p)
    flow = HistoryWorkflow(e, PROMPT)
    log = []

    def no_model(*args, **kwargs):
        raise AssertionError('Statistics fallback must be controller-driven')

    for period in ('all_time', 'year', 'month'):
        call = flow.chat(no_model, [], [{'name': TOOL}])['message']['tool_calls'][0]['function']
        assert call['name'] == TOOL
        args = call['arguments']
        assert args['time_range'] == period
        assert flow._allowed(TOOL, args, flow._options())
        result = (malformed() if period == 'all_time' else
                  stats(p, [row(A)] if period == 'month' else [],
                        time_range=period, available=period == 'month'))
        flow.observe(TOOL, args, e.observe(TOOL, args, result))
        log.append({'tool': TOOL, 'arguments': args, 'result': result})
    assert p.status == 'available' and p.time_range == 'month'
    assert p.counts == {A: 30}
    assert p.arguments() is None and not flow.recovery
    assert flow._options()[0][0] == 'wikipedia_music_on_this_day'
    assert [a['status'] for a in p.attempts] == ['malformed_json', 'empty_history', 'available']
    report = history_report(1, 23, log, personalized=True)
    assert 'Statistics range all_time: malformed_json' in report
    assert 'selected range: month' in report


def test_all_malformed_ranges_exhaust_once():
    p = HistoryPreferences('fixture')
    for period in STATISTICS_RANGES:
        args = p.arguments()
        assert args['time_range'] == period
        p.observe(args, malformed())
    assert p.arguments() is None
    assert p.time_range is None and not p.counts
    assert len(p.attempts) == 4
    assert 'malformed JSON' in p.limitation()
    assert 'no usable preference profile' in p.limitation()


@pytest.mark.parametrize('result', [
    malformed(status_code=401), malformed(status_code=403),
    malformed(status_code=429), malformed(service='MusicBrainz'),
    malformed(operation='write'), malformed(exception_type='ValueError'),
    {'ok': False, 'error_category': 'fatal'},
    {'ok': False, 'error_category': 'transient', 'error_details': {
        'service': 'ListenBrainz', 'operation': 'read', 'exception_type': 'ReadTimeout'}},
    *[{'ok': False, 'error_category': 'fatal' if code != 429 else 'transient',
       'error_details': {'service': 'ListenBrainz', 'operation': 'read',
                         'exception_type': 'HTTPStatusError', 'status_code': code}}
      for code in (401, 403, 429)],
])
def test_other_errors_remain_terminal(result):
    p = HistoryPreferences('fixture')
    p.observe(p.arguments(), result)
    assert p.status == 'provider_error'
    assert p.arguments() is None and not p.counts
    assert len(p.attempts) == 1


def test_account_mismatch_still_fails_closed_after_decode_error():
    p = HistoryPreferences('fixture')
    p.observe(p.arguments(), malformed())
    p.observe(p.arguments(), stats(p, [row(A)], username='other', time_range='year'))
    assert p.status == 'invalid_response' and p.arguments() is None
    assert not p.counts
