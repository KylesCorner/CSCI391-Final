"""Statistics fallback and evidence diagnostics, with no model or network calls."""
from pathlib import Path
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from history_preferences import HistoryPreferences, TOOL, STATISTICS_RANGES
from history_evidence import HistoryEvidence, render_history
from history_workflow import HistoryWorkflow
from history_diagnostics import history_report
from execution import AgentResult, RunStatus
from test_history_preferences import A, B, R, PROMPT, row, ok, stats, run_policy


def receive(prefs, rows, available=True):
    args = prefs.arguments()
    result = stats(prefs, rows, time_range=args['time_range'], available=available)
    prefs.observe(args, result)
    return {'tool': TOOL, 'arguments': args, 'result': result}


@pytest.mark.parametrize('selected', STATISTICS_RANGES)
def test_first_usable_range_wins(selected):
    p = HistoryPreferences('fixture')
    for period in STATISTICS_RANGES:
        assert p.arguments()['time_range'] == period
        receive(p, [row(A)] if period == selected else [], available=period == selected)
        if period == selected:
            break
    assert p.time_range == selected and p.status == 'available'
    assert p.counts == {A: 30}
    assert p.arguments() is None
    assert [a['time_range'] for a in p.attempts] == list(STATISTICS_RANGES[:STATISTICS_RANGES.index(selected)+1])


def test_unmapped_range_fallback_does_not_merge_ranges():
    p = HistoryPreferences('fixture')
    receive(p, [row(None)])
    assert p.status == 'no_mapped_artists'
    receive(p, [row(B, count=10)])
    assert p.counts == {B: 10} and p.time_range == 'year'
    assert p.arguments() is None


def test_all_ranges_unavailable_bounded():
    p = HistoryPreferences('fixture')
    for _ in STATISTICS_RANGES:
        receive(p, [], available=False)
    assert p.arguments() is None and p.time_range is None and not p.counts
    assert len(p.attempts) == 4
    assert 'does not establish an empty listening history' in p.limitation()


def test_provider_error_stops_fallback():
    p = HistoryPreferences('fixture')
    receive(p, [], available=False)
    p.observe(p.arguments(), {'ok': False})
    assert p.status == 'provider_error' and p.arguments() is None
    assert len(p.attempts) == 2


def test_mismatched_range_fails_closed():
    p = HistoryPreferences('fixture')
    receive(p, [], available=False)
    p.observe(p.arguments(), stats(p, [row(A)], time_range='month'))
    assert p.status == 'invalid_response' and p.arguments() is None and not p.counts


def test_fallback_controller_executes_next_range_without_model():
    p = HistoryPreferences('fixture'); e = HistoryEvidence(1, 23, preferences=p)
    flow = HistoryWorkflow(e, PROMPT)
    def no_model(*a, **k):
        raise AssertionError('Preference reads must be controller-supplied')
    for period in ('all_time', 'year', 'month'):
        action = flow.chat(no_model, [], [{'name': TOOL}])['message']['tool_calls'][0]['function']
        assert action['arguments']['time_range'] == period
        args = action['arguments']
        assert flow._allowed(TOOL, args, flow._options())
        result = stats(p, [row(A)] if period=='month' else [], time_range=period, available=period=='month')
        flow.observe(TOOL, args, e.observe(TOOL,args,result))
    assert flow._options()[0][0] == 'wikipedia_music_on_this_day'
    assert p.time_range == 'month' and not flow.recovery
    assert len(flow.attempted) == 3


def test_render_and_finalize_actual_range_and_sources():
    ev, flow, _, _ = run_policy()
    ev.preferences.time_range = 'month'
    result = AgentResult(answer='', steps=0, status=RunStatus.ANSWERED)
    render_history(result, ev, PROMPT)
    assert '30 monthly listens' in result.answer and 'top 25 monthly' in result.answer
    assert 'all-time' not in result.answer
    final = flow._finish('evidence_complete')['message']['tool_calls'][0]['function']['arguments']
    assert final['sources'] == result.sources and final['sources']
    assert final['answer'] == result.answer


def test_replay_monthly_only_legacy_log():
    p = HistoryPreferences('fixture', initial_range='month')
    log = [receive(p, [row(A)])]
    assert 'selected range: month' in history_report(1,23,log,personalized=True)


def test_replay_full_fallback_chain():
    p = HistoryPreferences('fixture')
    log = [receive(p,[],available=False), receive(p,[],available=False), receive(p,[row(A)])]
    report = history_report(1,23,log,personalized=True)
    assert 'selected range: month' in report
    assert 'Statistics range all_time: empty_history' in report
    assert 'Statistics range month: available' in report


def test_uninvestigated_candidates_not_failures():
    log = [{'tool':'wikipedia_music_on_this_day','arguments':{'month':1,'day':23},'result':ok('wikipedia_music_on_this_day',{'month':1,'day':23,'matches':[{'type':'deaths','year':2000,'article':{'title':'Fixture Artist'}}]})}]
    report = history_report(1,23,log,genre='jazz')
    assert 'Historical date: NOT EVALUATED' in report
    assert 'Genre (jazz): NOT EVALUATED' in report
    assert 'Artist identity: NOT EVALUATED' in report
    assert 'PAIR NOT EVALUATED' in report
    assert 'FAIL' not in report
