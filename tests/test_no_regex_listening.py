"""Keep the 0I listening implementation free of direct regular-expression usage."""
import ast
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src' / 'code'))
from account_access import (ACCOUNT_TOOL, COUNT_TOOL, PLAYLIST_TOOL, PLAYING_TOOL,
                            RECENT_TOOL, TOP_ARTISTS_TOOL, account_read_intent,
                            recent_count, top_artist_args, _playlist_url)


@pytest.mark.parametrize('module', ['account_access', 'agent', 'brainz', 'listening_history',
    'provider_retry', 'router', 'runtime_modes', 'tool_registry', 'tool_result'])
def test_no_regex_import_in_0i_sources(module):
    tree = ast.parse((ROOT / 'src' / 'code' / f'{module}.py').read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split('.')[0] not in {'re', 'regex'} for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or '').split('.')[0] not in {'re', 'regex'}


@pytest.mark.parametrize('prompt,tool', [
    ('  Please   show me my five most recent listens on ListenBrainz. ', RECENT_TOOL),
    ('Hello Encore, can you view the playlists on my ListenBrainz account?', PLAYLIST_TOOL),
    ('What’s my ListenBrainz username?', ACCOUNT_TOOL),
    ('How many total listens do I have on ListenBrainz?', COUNT_TOOL),
    ('What am I listening to right now?', PLAYING_TOOL),
    ('Who are my five most played artists this month?', TOP_ARTISTS_TOOL),
])
def test_standalone_commands(prompt, tool):
    assert account_read_intent(prompt) == tool


@pytest.mark.parametrize('prompt', [
    'What are my five most recent listens and save them?',
    'Show my five most recent listens. Delete the first one.',
    'What am I listening to right now? Add it to my playlist.',
    'How many total listens do I have this week?',
    'Show my five most recent listens by Duke Ellington',
    'Show me Alice’s playlists',
    'What is my token?',
    'Who are my five most played artists this month excluding jazz?',
    'Show my 26 most recent listens',
    'Show my 0 most recent listens',
])
def test_qualified_commands_fall_through(prompt):
    assert account_read_intent(prompt) is None


def test_bounded_parameters():
    assert recent_count('Show my 25 most recent listens') == 25
    assert recent_count('Show my 100 most recent listens') is None
    assert top_artist_args('Who are my top five artists last month?') == {'count': 5, 'time_range': 'month'}
    assert top_artist_args('Who are my top five artists this month?') == {'count': 5, 'time_range': 'this_month'}


def test_playlist_url_validation():
    root = 'https://listenbrainz.org/playlist/'
    identifier = '11111111-1111-4111-8111-111111111111'
    assert _playlist_url(root + identifier)
    for value in (None, root + '-' * 36, root + identifier + '?token=secret',
                  root + identifier + '/other', 'https://other.invalid/playlist/' + identifier):
        assert not _playlist_url(value)


def test_router_preserves_schema_expansion():
    from router import Domain, ToolRouter
    router = ToolRouter(lambda _: '{"domains":["catalog"]}')
    decision = router.route('Find five swing jazz recordings that I have not played in the last seven days.')
    assert set(decision.domains) == {Domain.CATALOG, Domain.LISTENING}
    assert router.route('Find five songs that I have played in the last seven days.').domains == (Domain.CATALOG,)


@pytest.mark.parametrize('kind,phase', [('ConnectTimeout','connect'), ('ReadTimeout','read'),
    ('WriteTimeout','write'), ('PoolTimeout','pool')])
def test_provider_timeout_keeps_endpoint_and_retry_contract(kind, phase, monkeypatch):
    import httpx
    import provider_retry
    from brainz import BrainzTools
    from tool_result import ToolFailure
    calls = []
    private = 'https://example.invalid/user/private-person?token=unconfigured-secret'

    def handler(request):
        calls.append(request)
        raise getattr(httpx, kind)(private, request=request)

    monkeypatch.setattr(provider_retry.time, 'sleep', lambda _: None)
    client = object.__new__(BrainzTools)
    with httpx.Client(base_url='https://api.listenbrainz.org/1/', timeout=2.5,
                      transport=httpx.MockTransport(handler)) as client._lb:
        for suffix, endpoint in [('listens', 'lb_listens'), ('playlists', 'lb_user_other')]:
            with pytest.raises(ToolFailure) as caught:
                client._get('ListenBrainz', 'user/private-person/' + suffix)
            assert caught.value.category == 'transient'
            assert caught.value.details == {'service': 'ListenBrainz', 'operation': 'read',
                'exception_type': kind, 'timeout_phase': phase, 'timeout_seconds': 2.5,
                'attempt': 3, 'endpoint': endpoint}
            assert 'private-person' not in str(caught.value)
            assert 'unconfigured-secret' not in str(caught.value)
    assert len(calls) == 6
