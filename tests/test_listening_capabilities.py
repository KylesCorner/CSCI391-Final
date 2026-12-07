"""Milestone 0I-A: provider contracts and deterministic listening reads.

All HTTP requests use MockTransport. No real token or network is needed.
"""
from pathlib import Path
import sys

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))

from account_access import account_chat, account_read_intent, COUNT_TOOL, PLAYING_TOOL, RECENT_TOOL
from brainz import BrainzTools, tool_definitions
from execution import LoopContext, RunStatus
from react_loop import ReActLoop
from runtime_modes import FixtureBrainz, ACCOUNT
from tool_registry import ToolMetadata, ToolRegistry

TRACK = {'track_metadata': {'artist_name': 'Fixture Artist', 'track_name': 'Fixture Track'}}


@pytest.fixture
def setup_provider(monkeypatch):
    monkeypatch.setenv('MUSICBRAINZ_CONTACT', 'fixture@example.invalid')
    monkeypatch.setenv('LISTENBRAINZ_USER', 'own-account')
    monkeypatch.setenv('LISTENBRAINZ_TOKEN', 'test-secret-token')
    clients = []

    def make(payload=None, *, status=200, html=False):
        requests = []

        def reply(request):
            requests.append(request)
            assert request.method == 'GET'
            if html:
                return httpx.Response(status, text='<html>not JSON</html>')
            return httpx.Response(status, json=payload)

        brainz = BrainzTools()
        clients.append(brainz)
        brainz._lb.close()
        brainz._lb = httpx.Client(base_url='https://api.listenbrainz.org/1/',
                                  transport=httpx.MockTransport(reply))
        registry = ToolRegistry()
        registry.register_group([spec for spec in tool_definitions() if spec['name'].startswith('listenbrainz_')],
                                brainz.execute_tool, metadata=ToolMetadata(source='ListenBrainz', cost='free'))
        return brainz, registry, requests

    yield make
    for brainz in clients:
        brainz.close()


@pytest.mark.parametrize('args,account', [({}, 'own-account'),
    ({'username': 'LISTENBRAINZ_USER'}, 'own-account'),
    ({'username': 'other-account'}, 'other-account'),
    ({'username': 'Other User'}, 'Other User')])
def test_count_uses_exact_endpoint(setup_provider, args, account):
    _, registry, requests = setup_provider({'payload': {'count': 12542}})
    result = registry.execute_tool(COUNT_TOOL, args)
    assert result['ok'] and result['data']['count'] == 12542
    assert result['data']['username'] == account
    assert requests[0].url.path == f'/1/user/{account}/listen-count'
    assert not requests[0].url.query
    assert len(requests) == 1


@pytest.mark.parametrize('count', [0, 12542])
def test_count_valid_including_zero(setup_provider, count):
    _, registry, _ = setup_provider({'payload': {'count': count}})
    result = registry.execute_tool(COUNT_TOOL, {})
    assert result['ok'] and result['data']['count'] == count


@pytest.mark.parametrize('payload', [None, {}, {'payload': {}}, {'payload': {'count': -1}},
    {'payload': {'count': True}}, {'payload': {'count': '12'}}, {'payload': {'count': 1.5}}])
def test_bad_count_never_becomes_zero(setup_provider, payload):
    _, registry, _ = setup_provider(payload)
    result = registry.execute_tool(COUNT_TOOL, {})
    assert not result['ok'] and result['error_category'] == 'fatal'


def test_playing_now_positive(setup_provider):
    _, registry, requests = setup_provider({'payload': {'playing_now': True, 'listens': [TRACK]}})
    result = registry.execute_tool(PLAYING_TOOL, {})
    assert result['ok'] and result['data']['playing_now'] is True
    assert result['data']['listen']['title'] == 'Fixture Track'
    assert requests[0].url.path.endswith('/playing-now')


@pytest.mark.parametrize('payload', [{'payload': {'playing_now': False, 'listens': []}},
                                      {'payload': {'listens': []}}])
def test_no_playback_is_successful_observation(setup_provider, payload):
    _, registry, _ = setup_provider(payload)
    result = registry.execute_tool(PLAYING_TOOL, {})
    assert result['ok'] and result['data']['playing_now'] is False and result['data']['listen'] is None


@pytest.mark.parametrize('payload', [{'payload': {}}, {'payload': {'playing_now': True, 'listens': []}},
    {'payload': {'playing_now': False, 'listens': [TRACK]}}, {'payload': {'listens': [TRACK]}},
    {'payload': {'playing_now': True, 'listens': [TRACK, TRACK]}},
    {'payload': {'playing_now': True, 'listens': [{}]}}])
def test_malformed_playback_not_absence(setup_provider, payload):
    _, registry, _ = setup_provider(payload)
    result = registry.execute_tool(PLAYING_TOOL, {})
    assert not result['ok'] and result['error_category'] == 'fatal'


@pytest.mark.parametrize('tool', [COUNT_TOOL, PLAYING_TOOL, RECENT_TOOL])
def test_http_error_not_success(setup_provider, tool):
    _, registry, requests = setup_provider({}, status=404)
    result = registry.execute_tool(tool, {})
    assert not result['ok'] and result['error_details']['status_code'] == 404
    assert len(requests) == 1


def test_invalid_json_is_failure(setup_provider):
    _, registry, _ = setup_provider(html=True)
    result = registry.execute_tool(COUNT_TOOL, {})
    assert not result['ok'] and result['error_details']['exception_type'] == 'JSONDecodeError'


def test_missing_config_does_not_query_placeholder(setup_provider, monkeypatch):
    _, registry, requests = setup_provider({'payload': {'count': 1}})
    monkeypatch.delenv('LISTENBRAINZ_USER')
    result = registry.execute_tool(COUNT_TOOL, {})
    assert not result['ok'] and result['error_category'] == 'input' and not requests
    assert registry.execute_tool(COUNT_TOOL, {'username': 'other-account'})['ok']


@pytest.mark.parametrize('username', ['..', 'bad/path', 'bad%2Fpath', 'bad?query', 'test-secret-token'])
def test_invalid_username_does_not_send_http(setup_provider, username):
    _, registry, requests = setup_provider({'payload': {'count': 1}})
    result = registry.execute_tool(COUNT_TOOL, {'username': username})
    assert not result['ok'] and not requests and username not in result['error']


def test_recent_listens_preserves_duplicates_and_order(setup_provider):
    _, registry, requests = setup_provider({'payload': {'listens': [TRACK, TRACK]}})
    result = registry.execute_tool(RECENT_TOOL, {'count': 2, 'username': 'LISTENBRAINZ_USER'})
    assert result['ok'] and len(result['data']['listens']) == 2
    assert requests[0].url.path == '/1/user/own-account/listens'
    assert requests[0].url.params['count'] == '2'


def test_recent_malformed_is_not_empty(setup_provider):
    _, registry, _ = setup_provider({'payload': {}})
    assert not registry.execute_tool(RECENT_TOOL, {})['ok']


def test_count_bound_is_actionable_and_nonmutating(setup_provider):
    _, registry, requests = setup_provider({'payload': {'listens': []}})
    result = registry.execute_tool(RECENT_TOOL, {'count': 100})
    assert not result['ok'] and 'count' in result['error'] and '1 and 25' in result['error']
    assert not requests
    assert registry.execute_tool(RECENT_TOOL, {'count': 25})['ok']


def test_schema_errors_do_not_echo_rejected_values(setup_provider):
    _, registry, requests = setup_provider({'payload': {'count': 1}})
    result = registry.execute_tool(COUNT_TOOL, {'test-secret-token': 'test-secret-token'})
    assert not result['ok'] and 'test-secret-token' not in result['error'] and not requests


@pytest.mark.parametrize('prompt,tool', [
    ('How many total listens do I have?', COUNT_TOOL),
    ('How many total listens do I have on ListenBrainz?', COUNT_TOOL),
    ('What am I listening to right now?', PLAYING_TOOL),
    ('What are my 10 most recent listens?', RECENT_TOOL),
    ('Show me my five most recent listens on ListenBrainz.', RECENT_TOOL),
])
def test_exact_requests_recognized(prompt, tool):
    assert account_read_intent(prompt) == tool


@pytest.mark.parametrize('prompt', ['How many listens do I have this month?',
    'What is Alice listening to right now?', 'What am I listening to right now? Add it to my playlist.',
    'Show my 100 most recent listens', 'Show my five most recent listens and save them'])
def test_qualified_requests_not_intercepted(prompt):
    assert account_read_intent(prompt) is None


def run_controller(registry, prompt):
    tool = account_read_intent(prompt)
    evidence = []
    schemas = [spec for spec in registry.tool_definitions() if spec['name'] == tool]

    def execute(name, args):
        result = registry.execute_tool(name, args)
        evidence.append({'tool': name, 'result': result})
        return result

    return ReActLoop().run(LoopContext(messages=[{'role': 'user', 'content': prompt}], tools=schemas,
        chat=lambda history, *, tools: account_chat(tool, evidence, tools, prompt=prompt),
        execute_tool=execute, max_steps=2, max_tool_calls=2))


@pytest.mark.parametrize('prompt,payload,expected', [
    ('How many total listens do I have?', {'payload': {'count': 12542}}, '12,542'),
    ('What am I listening to right now?', {'payload': {'listens': [], 'playing_now': False}}, 'no current playback'),
    ('What am I listening to right now?', {'payload': {'listens': [TRACK], 'playing_now': True}}, 'Fixture Track'),
    ('What are my 10 most recent listens?', {'payload': {'listens': [TRACK]*10}}, '10 recent listens'),
])
def test_real_react_executor_with_controller(setup_provider, prompt, payload, expected):
    _, registry, requests = setup_provider(payload)
    result = run_controller(registry, prompt)
    assert result.status == RunStatus.ANSWERED and result.confidence == 'high'
    assert result.steps == 2 and len(requests) == 1
    assert expected in result.answer and len(result.sources) == 1
    assert [row['tool'] for row in result.tool_log] == [account_read_intent(prompt), 'final_answer']


def test_controller_failure_is_bounded_and_not_invented(setup_provider):
    _, registry, requests = setup_provider({}, status=404)
    result = run_controller(registry, 'How many total listens do I have?')
    assert result.status == RunStatus.LOW_CONFIDENCE and len(requests) == 1
    assert not result.sources and 'failed' in result.answer


def test_offline_reads_remain_isolated(monkeypatch):
    monkeypatch.setenv('LISTENBRAINZ_USER', 'real-account-not-fixture')
    brainz = FixtureBrainz()
    assert brainz.execute_tool(COUNT_TOOL, {})['data']['username'] == ACCOUNT
    assert brainz.execute_tool(PLAYING_TOOL, {'username': 'LISTENBRAINZ_USER'})['data']['playing_now'] is False
    assert not brainz.execute_tool(COUNT_TOOL, {'username': 'real-account-not-fixture'})['ok']
