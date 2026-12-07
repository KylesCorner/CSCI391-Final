"""0I-B provider integration tests: mocked HTTP and bounded history coverage."""
from pathlib import Path
import sys
import json

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from brainz import BrainzTools, tool_definitions, STATISTICS_RANGES
from account_access import TOP_ARTISTS_TOOL, account_read_intent, top_artist_args, account_chat
from listening_history import check_candidates, WINDOW_SECONDS
import listening_history
from provider_retry import RetryPolicy
from tool_registry import ToolRegistry, ToolMetadata
from tool_result import ToolFailure
from runtime_modes import FixtureBrainz, ACCOUNT
from execution import LoopContext, RunStatus
from react_loop import ReActLoop

NOW = 1800000000
START = NOW - WINDOW_SECONDS
A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
C = '33333333-3333-4333-8333-333333333333'
CANDIDATES = [{'mbid': A, 'title': 'Tune A', 'artist': 'Artist A'},
              {'mbid': B, 'title': 'Tune B', 'artist': 'Artist B'},
              {'mbid': C, 'title': 'Tune C', 'artist': 'Artist C'}]
TOOL = 'listenbrainz_check_recent_recordings'
PROMPT = 'Who are my five most played artists this month?'


class Trace:
    def __init__(self):
        self.events = []
    def emit(self, event, **fields):
        self.events.append({'event': event, **fields})


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv('LISTENBRAINZ_USER', 'private-fixture-account')
    monkeypatch.setenv('LISTENBRAINZ_TOKEN', 'private-fixture-secret')
    monkeypatch.setenv('MUSICBRAINZ_CONTACT', 'fixture@example.invalid')
    clients = []
    def make(handler):
        calls = []
        def record(request):
            calls.append(request)
            return handler(request)
        brainz = BrainzTools()
        clients.append(brainz)
        brainz._lb.close()
        brainz._lb = httpx.Client(base_url='https://api.listenbrainz.org/1/', transport=httpx.MockTransport(record))
        brainz.retry_trace = Trace()
        brainz.retry_policy = RetryPolicy(max_attempts=1)
        registry = ToolRegistry()
        registry.register_group([d for d in tool_definitions() if d['name'].startswith('listenbrainz_')],
                                brainz.execute_tool, metadata=ToolMetadata(source='ListenBrainz', cost='free'))
        return brainz, registry, calls
    yield make
    for brainz in clients:
        brainz.close()


def stats(period='this_month'):
    return {'payload': {'range': period, 'from_ts': 100, 'to_ts': 200, 'last_updated': 201,
        'artists': [{'artist_name': 'First', 'listen_count': 25}, {'artist_name': 'Second', 'listen_count': 10}]}}


@pytest.mark.parametrize('period', STATISTICS_RANGES)
def test_valid_ranges(provider, period):
    _, reg, calls = provider(lambda _: httpx.Response(200, json=stats(period)))
    r = reg.execute_tool(TOP_ARTISTS_TOOL, {'count': 5, 'time_range': period})
    assert r['ok'] and r['data']['time_range'] == period
    assert r['data']['last_updated'] == 201
    assert calls[0].url.params['range'] == period
    assert [x['artist_name'] for x in r['data']['artists']] == ['First', 'Second']


@pytest.mark.parametrize('bad', ['last_month', '30_days', 'monthly', '', 'this month'])
def test_invalid_ranges_no_http(provider, bad):
    b, reg, calls = provider(lambda _: pytest.fail('invalid range reached network'))
    for r in (reg.execute_tool(TOP_ARTISTS_TOOL, {'time_range': bad}),
              b.execute_tool(TOP_ARTISTS_TOOL, {'time_range': bad}),
              b.execute_tool('listenbrainz_sitewide_top_artists', {'time_range': bad})):
        assert not r['ok'] and r['error_category'] == 'input'
    assert not calls


@pytest.mark.parametrize('tool', [TOP_ARTISTS_TOOL, 'listenbrainz_sitewide_top_artists'])
def test_204_distinct_from_empty_json(provider, tool):
    _, reg, _ = provider(lambda _: httpx.Response(204))
    r = reg.execute_tool(tool, {})
    assert r['ok'] and r['data']['available'] is False and r['data']['artists'] == []
    _, reg, _ = provider(lambda _: httpx.Response(200, json={}))
    assert not reg.execute_tool(tool, {})['ok']


@pytest.mark.parametrize('data', [{'payload': {}}, {'payload': {'range': 'month', 'artists': []}},
    {'payload': {'artists': [{'artist_name': 'Name', 'listen_count': True}]}},
    {'payload': {'artists': [{'artist_name': 'Name', 'listen_count': -2}]}},
    {'payload': {'artists': [{'artist_name': '', 'listen_count': 2}]}}])
def test_invalid_statistics(provider, data):
    _, reg, _ = provider(lambda _: httpx.Response(200, json=data))
    r = reg.execute_tool(TOP_ARTISTS_TOOL, {'time_range': 'this_month'})
    assert not r['ok'] and r['error_category'] == 'fatal'


def test_valid_empty_statistics(provider):
    _, reg, _ = provider(lambda _: httpx.Response(200, json={'payload': {'range': 'this_month', 'artists': []}}))
    r = reg.execute_tool(TOP_ARTISTS_TOOL, {'time_range': 'this_month'})
    assert r['ok'] and r['data']['available'] is True and r['data']['artists'] == []


@pytest.mark.parametrize('period,expected', [('this month','this_month'), ('last month','month'),
    ('this week','this_week'), ('last week','week'), ('this year','this_year'), ('last year','year'), ('of all time','all_time')])
def test_explicit_period_parser(period, expected):
    prompt = f'Who are my five most played artists {period}?'
    assert account_read_intent(prompt) == TOP_ARTISTS_TOOL
    assert top_artist_args(prompt) == {'count': 5, 'time_range': expected}


@pytest.mark.parametrize('prompt', ['Who are my top five artists this month and make a playlist?',
    'Who are their five most played artists this month?', 'Show my top 26 artists this month',
    'Who are my top five artists in the past 30 days?'])
def test_unsupported_rankings_not_intercepted(prompt):
    assert account_read_intent(prompt) is None


@pytest.mark.parametrize('available', [True, False])
def test_monthly_account_controller(provider, available):
    _, reg, calls = provider(lambda _: httpx.Response(200, json=stats()) if available else httpx.Response(204))
    schemas = reg.tool_definitions() + [{'name': 'final_answer', 'parameters': {'type': 'object'}}]
    evidence = []
    def execute(tool, arguments):
        result = reg.execute_tool(tool, arguments)
        evidence.append({'tool': tool, 'result': result})
        return result
    result = ReActLoop().run(LoopContext(messages=[], tools=schemas,
        chat=lambda history, *, tools: account_chat(TOP_ARTISTS_TOOL, evidence, tools, prompt=PROMPT),
        execute_tool=execute))
    assert result.steps == 2 and len(calls) == 1
    assert calls[0].url.params['range'] == 'this_month'
    assert result.status == (RunStatus.ANSWERED if available else RunStatus.LOW_CONFIDENCE)
    assert ('First' in result.answer) == available


def listen(ts, mid=None, title='Different', artist='Other', *, submitted=None):
    meta = {'track_name': title, 'artist_name': artist}
    if mid:
        meta['mbid_mapping'] = {'recording_mbid': mid}
    if submitted:
        meta['additional_info'] = {'recording_mbid': submitted}
    return {'listened_at': ts, 'track_metadata': meta}


def paged(rows):
    calls = []
    def fetch(params):
        calls.append(params.copy())
        assert set(params) == {'count', 'max_ts'}
        return {'payload': {'listens': [row for row in rows if row['listened_at'] < params['max_ts']][:params['count']]}}
    return fetch, calls


@pytest.fixture(autouse=True)
def small_pages(monkeypatch):
    monkeypatch.setattr(listening_history, 'PAGE_SIZE', 3)


def statuses(data):
    return {row['mbid']: row['status'] for row in data['checks']}


def test_overlapping_pages_and_inclusive_window():
    rows = [listen(NOW, A), listen(NOW-1), listen(NOW-1),
            listen(NOW-1, B), listen(START), listen(START-1, C)]
    fetch, calls = paged(rows)
    r = check_candidates(fetch, CANDIDATES, now=NOW)
    # The boundary is saturated in the second page (three ties). No skip allowed.
    assert not r['window_complete'] and r['coverage_reason'] == 'timestamp_boundary_saturated'
    assert statuses(r) == {A: 'recent_match', B: 'recent_match', C: 'unknown'}
    assert [x['max_ts'] for x in calls] == [NOW+1, NOW]


def test_multi_page_complete_with_ties_and_cutoff():
    rows = [listen(NOW, A), listen(NOW-1), listen(NOW-2),
            listen(NOW-2, B), listen(START), listen(START-1, C)]
    fetch, calls = paged(rows)
    r = check_candidates(fetch, CANDIDATES, now=NOW)
    assert r['window_complete'] and r['pages'] == 3
    assert statuses(r) == {A: 'recent_match', B: 'recent_match', C: 'not_found_in_scrobbles'}
    assert r['from_ts'] == START and r['to_ts'] == NOW
    assert [x['max_ts'] for x in calls] == [NOW+1, NOW-1, START+1]


def test_submitted_and_title_artist_fallback():
    fetch, _ = paged([listen(NOW, submitted=A), listen(START, title='  TUNE B ', artist=' ARTIST  B ')])
    r = check_candidates(fetch, CANDIDATES, now=NOW)
    assert r['window_complete'] and r['unmapped_listens_present']
    assert statuses(r) == {A: 'recent_match', B: 'recent_match', C: 'not_found_in_scrobbles'}


def test_empty_history():
    fetch, calls = paged([])
    r = check_candidates(fetch, CANDIDATES, now=NOW)
    assert r['window_complete'] and len(calls) == 1
    assert set(statuses(r).values()) == {'not_found_in_scrobbles'}


def test_page_limit_never_certifies_absence(monkeypatch):
    monkeypatch.setattr(listening_history, 'MAX_PAGES', 2)
    fetch, calls = paged([listen(NOW-i) for i in range(20)])
    r = check_candidates(fetch, CANDIDATES, now=NOW)
    assert not r['window_complete'] and r['coverage_reason'] == 'page_limit'
    assert len(calls) == 2 and set(statuses(r).values()) == {'unknown'}


@pytest.mark.parametrize('rows', [[listen(NOW+1)], [listen(NOW-1), listen(NOW)], [{'listened_at': NOW}],
    [{'listened_at': None}], [{}], None])
def test_invalid_history_fails_closed(rows):
    with pytest.raises(ToolFailure):
        check_candidates(lambda _: {'payload': {'listens': rows}}, CANDIDATES, now=NOW)


@pytest.mark.parametrize('candidates', [[], [CANDIDATES[0], CANDIDATES[0]], [{'mbid': 'invalid', 'title':'A', 'artist':'B'}],
    [{'mbid': A, 'title':' ', 'artist':'B'}], [{'mbid': A, 'title':1, 'artist':'B'}]])
def test_bad_candidates_no_fetch(candidates):
    with pytest.raises(ValueError):
        check_candidates(lambda _: pytest.fail('invalid candidates reached network'), candidates, now=NOW)


def test_provider_history_tool_and_diagnostics(provider, monkeypatch):
    monkeypatch.setattr(listening_history.time, 'time', lambda: NOW)
    b, reg, calls = provider(lambda _: httpx.Response(200, json={'payload': {'listens': [listen(NOW, A)]}}))
    r = reg.execute_tool(TOOL, {'candidates': CANDIDATES})
    assert r['ok'] and r['data']['window_complete']
    assert statuses(r['data'])[A] == 'recent_match'
    assert calls[0].url.path.endswith('/private-fixture-account/listens')
    assert calls[0].url.params['max_ts'] == str(NOW+1)
    assert 'listens' not in r['data']
    assert b.retry_trace.events[0]['endpoint'] == 'lb_listens'


def test_later_page_failure_cannot_return_absence(provider, monkeypatch):
    monkeypatch.setattr(listening_history.time, 'time', lambda: NOW)
    def handler(req):
        if int(req.url.params['max_ts']) == NOW+1:
            return httpx.Response(200, json={'payload': {'listens': [listen(NOW), listen(NOW-1), listen(NOW-2)]}})
        return httpx.Response(503)
    _, reg, calls = provider(handler)
    r = reg.execute_tool(TOOL, {'candidates': CANDIDATES})
    assert not r['ok'] and 'data' not in r and len(calls) == 2


@pytest.mark.parametrize('status,header,body,media', [(200,'text/html; private-fixture-secret','<html>private-fixture-secret</html>','html'),
    (200,'application/json','not JSON private-fixture-secret','json'), (404,'text/plain','private-fixture-secret','other')])
def test_safe_diagnostics(provider, status, header, body, media):
    b, reg, calls = provider(lambda _: httpx.Response(status, headers={'Content-Type': header}, content=body))
    r = reg.execute_tool(TOP_ARTISTS_TOOL, {'time_range':'this_month'})
    assert not r['ok'] and len(calls) == 1
    details = r['error_details']
    assert details['status_code'] == status and details['response_media'] == media and details['endpoint'] == 'lb_user_artists'
    diagnostic = json.dumps([r, b.retry_trace.events])
    assert 'private-fixture-secret' not in diagnostic and 'private-fixture-account' not in diagnostic


def test_offline_fixture_exclusion():
    b = FixtureBrainz()
    r = b.execute_tool(TOOL, {'candidates': CANDIDATES, 'username': ACCOUNT})
    assert r['ok'] and r['data']['synthetic'] and r['data']['window_complete']
    assert not b.execute_tool(TOOL, {'candidates': CANDIDATES, 'username': 'real-account'})['ok']
