"""0I-C: actual provider adapters and registry, synthetic HTTP only."""
import ast
import json
from pathlib import Path
import sys

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src' / 'code'))
from brainz import BrainzTools, tool_definitions
from music_tools import MusicTools, tool_definitions as music_definitions
from provider_retry import RetryPolicy
from tool_registry import ToolMetadata, ToolRegistry

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
C = '33333333-3333-4333-8333-333333333333'
R = '44444444-4444-4444-8444-444444444444'
U = 'fixture-user'
REL = 'musicbrainz_get_artist_relationships'
FRESH = 'get_fresh_releases'
REC = 'listenbrainz_recommend_recordings'


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv('LISTENBRAINZ_USER', U)
    monkeypatch.setenv('MUSICBRAINZ_CONTACT', 'fixture@example.invalid')
    monkeypatch.setattr(BrainzTools, '_throttle_musicbrainz', staticmethod(lambda: None))
    clients = []

    def make(handler):
        calls = []
        def transport(request):
            assert request.method == 'GET'
            calls.append(request)
            return handler(request)
        b = BrainzTools()
        b.retry_policy = RetryPolicy(max_attempts=1)
        b._lb.close()
        b._mb.close()
        b._lb = httpx.Client(base_url='https://api.listenbrainz.org/1/', transport=httpx.MockTransport(transport))
        b._mb = httpx.Client(base_url='https://musicbrainz.org/ws/2/', transport=httpx.MockTransport(transport))
        m = MusicTools(b, memory_path=tmp_path / 'unused.sqlite3', user_id=U)
        clients.append((b, m))
        reg = ToolRegistry()
        for prefix, source in [('musicbrainz_', 'MusicBrainz'), ('listenbrainz_', 'ListenBrainz')]:
            reg.register_group([d for d in tool_definitions() if d['name'].startswith(prefix)],
                               b.execute_tool, metadata=ToolMetadata(source=source, cost='free'))
        reg.register_group([d for d in music_definitions() if d['name'] in (FRESH, 'verify_recordings')],
                           m.execute_tool, metadata=ToolMetadata(source='ListenBrainz', cost='free'))
        return b, m, reg, calls
    yield make
    for b, m in clients:
        b.close()
        m.close()
    assert not (tmp_path / 'unused.sqlite3').exists()


def release(mbid=R, **kw):
    return {'release_mbid': mbid, 'artist_credit_name': 'Fixture artist',
            'release_name': 'Fixture album', 'release_date': '2026-12-01', **kw}


@pytest.mark.parametrize('wrapped', [True, False])
def test_fresh_uses_personal_endpoint_by_default(setup, wrapped):
    rows = [release(), release(), release(B)]
    body = {'payload': {'releases': rows}} if wrapped else rows
    _, _, reg, calls = setup(lambda _: httpx.Response(200, json=body))
    r = reg.execute_tool(FRESH, {'limit': 1})
    assert r['ok'] and r['data']['scope'] == 'personal'
    assert r['data']['username'] == U
    assert r['data']['returned'] == 1 and r['data']['truncated']
    assert r['data']['total_distinct_provider_releases'] == 2
    assert r['data']['releases'][0]['release_date'] == '2026-12-01'
    assert len(calls) == 1 and calls[0].url.path == f'/1/user/{U}/fresh_releases'
    assert calls[0].url.params['days'] == '14'


@pytest.mark.parametrize('username', [None, 'LISTENBRAINZ_USER', 'other-user'])
def test_explicit_account_and_sentinel(setup, username):
    _, _, reg, calls = setup(lambda _: httpx.Response(200, json=[]))
    args = {} if username is None else {'username': username}
    r = reg.execute_tool(FRESH, args)
    expected = U if username in (None, 'LISTENBRAINZ_USER') else username
    assert r['ok'] and r['data']['username'] == expected and r['data']['available']
    assert calls[0].url.path == f'/1/user/{expected}/fresh_releases'


def test_sitewide_requires_explicit_scope(setup):
    _, _, reg, calls = setup(lambda _: httpx.Response(200, json=[release()]))
    r = reg.execute_tool(FRESH, {'scope': 'sitewide', 'release_date': '2026-12-02', 'future': False})
    assert r['ok'] and r['data']['username'] is None and r['data']['scope'] == 'sitewide'
    assert r['data']['releases'][0]['relative_to_pivot'] == 'past'
    assert calls[0].url.path == '/1/explore/fresh-releases/'
    assert calls[0].url.params['release_date'] == '2026-12-02'
    assert calls[0].url.params['future'] == 'false'


@pytest.mark.parametrize('args', [{'days': 0}, {'days': 91}, {'days': True}, {'limit': 26},
    {'scope': 'automatic'}, {'scope': 'sitewide', 'username': U}, {'release_date': '2026-12-01'},
    {'scope': 'sitewide', 'release_date': 'invalid'}, {'past': False, 'future': False}])
def test_invalid_fresh_args_never_read(setup, args):
    _, _, reg, calls = setup(lambda _: pytest.fail('Unexpected HTTP read'))
    assert not reg.execute_tool(FRESH, args)['ok']
    assert calls == []


@pytest.mark.parametrize('body', [{}, {'payload': {}}, {'payload': {'releases': None}},
    [None], [release('invalid')], [release(release_date='invalid')], [release(release_name='')]])
def test_invalid_fresh_not_empty_success(setup, body):
    _, _, reg, _ = setup(lambda _: httpx.Response(200, json=body))
    r = reg.execute_tool(FRESH, {})
    assert not r['ok'] and r['error_category'] == 'fatal'


@pytest.mark.parametrize('status', [204, 404, 503])
def test_personal_unavailability_does_not_fall_back_global(setup, status):
    _, _, reg, calls = setup(lambda _: httpx.Response(status))
    r = reg.execute_tool(FRESH, {})
    assert len(calls) == 1 and '/user/' in calls[0].url.path
    if status == 204:
        assert r['ok'] and not r['data']['available']
    else:
        assert not r['ok']


def related(id=B, kind='member of band', **kw):
    return {'target-type': 'artist', 'artist': {'id': id, 'name': 'Related artist'},
            'type': kind, 'direction': 'forward', 'begin': '1940', 'end': '1942',
            'attributes': ['guitar'], **kw}


def test_artist_relationships_filters_before_limit(setup):
    raw = {'id': A, 'name': 'Subject artist', 'relations': [
        *[{'target-type': 'url', 'url': {'resource': 'https://example.invalid'}} for _ in range(30)],
        related(), related(C, 'is person'), related(R, 'married')]}
    _, m, reg, calls = setup(lambda _: httpx.Response(200, json=raw))
    r = reg.execute_tool(REL, {'artist_mbid': A, 'limit': 2})
    assert r['ok'] and len(calls) == 1
    assert calls[0].url.path == f'/ws/2/artist/{A}' and calls[0].url.params['inc'] == 'artist-rels'
    data = r['data']
    assert data['returned'] == 2 and data['total_relationships'] == 3 and data['truncated']
    assert data['relationships'][0]['relationship_type'] == 'member of band'
    assert data['relationships'][0]['direction'] == 'forward'
    assert data['relationships'][0]['attributes'] == ['guitar']
    assert 'do not by themselves prove a shared recording' in data['warning']
    m.observe(REL, r)
    assert not m.verified_recordings


@pytest.mark.parametrize('raw', [{}, {'id': B, 'name': 'Subject artist', 'relations': []},
    {'id': A, 'name': 'Subject artist'}, {'id': A, 'name': 'Subject artist', 'relations': [related('bad-id')]},
    {'id': A, 'name': 'Subject artist', 'relations': [related(direction='unknown')]},
    {'id': A, 'name': 'Subject artist', 'relations': [None]}])
def test_bad_artist_relationship_payload_fails(setup, raw):
    _, _, reg, _ = setup(lambda _: httpx.Response(200, json=raw))
    result = reg.execute_tool(REL, {'artist_mbid': A})
    assert not result['ok'] and result['error_category'] == 'fatal'


def test_empty_relationships_does_not_prove_no_collaboration(setup):
    _, _, reg, _ = setup(lambda _: httpx.Response(200, json={'id': A, 'name': 'Subject artist', 'relations': []}))
    r = reg.execute_tool(REL, {'artist_mbid': A})
    assert r['ok'] and r['data']['returned'] == 0
    assert 'missing links do not prove no collaboration' in r['data']['warning']


def test_invalid_artist_id_does_not_reach_http(setup):
    _, _, reg, calls = setup(lambda _: pytest.fail('Unexpected HTTP read'))
    assert not reg.execute_tool(REL, {'artist_mbid': 'artist name'})['ok']
    assert not calls


def recommendations(**kw):
    return {'payload': {'user_name': U, 'entity': 'recording', 'type': 'similar',
        'mbids': [{'recording_mbid': B, 'score': 3.2}, {'recording_mbid': B, 'score': 3.1},
                  {'recording_mbid': C, 'score': 2.2}], **kw}}


def test_recommendations_provider_rank_and_separate_verification(setup):
    def handler(request):
        if request.url.host == 'api.listenbrainz.org':
            return httpx.Response(200, json=recommendations())
        assert request.url.path == f'/ws/2/recording/{B}'
        return httpx.Response(200, json={'id': B, 'title': 'Fixture recording',
            'artist-credit': [{'name': 'Fixture artist', 'artist': {'id': A}}]})
    _, m, reg, calls = setup(handler)
    recs = reg.execute_tool(REC, {'count': 1})
    assert recs['ok'] and recs['data']['recordings'] == [{'recording_mbid': B, 'score': 3.2}]
    assert calls[0].url.path == f'/1/cf/recommendation/user/{U}/recording'
    assert 'artist_type' not in calls[0].url.params
    assert m.verified_recordings == set()
    result = reg.execute_tool('verify_recordings', {'recording_mbids': [B]})
    assert result['ok'] and result['data']['all_verified']
    assert result['data']['recordings'][0]['title'] == 'Fixture recording'
    assert m.verified_recordings == {B}


@pytest.mark.parametrize('body', [{}, recommendations(user_name='other'), recommendations(entity='artist'),
    recommendations(mbids=None), recommendations(mbids=[{'recording_mbid': 'invalid'}]),
    recommendations(mbids=[{'recording_mbid': B, 'score': True}])])
def test_malformed_or_wrong_account_recommendations_fail(setup, body):
    _, _, reg, _ = setup(lambda _: httpx.Response(200, json=body))
    r = reg.execute_tool(REC, {})
    assert not r['ok'] and r['error_category'] == 'fatal'


def test_recommendations_204_vs_empty(setup):
    _, _, reg, calls = setup(lambda _: httpx.Response(204))
    r = reg.execute_tool(REC, {})
    assert r['ok'] and not r['data']['available'] and len(calls) == 1
    _, _, reg, _ = setup(lambda _: httpx.Response(200, json=recommendations(mbids=[])))
    r = reg.execute_tool(REC, {})
    assert r['ok'] and r['data']['available'] and r['data']['returned'] == 0


def test_recommendation_type_not_falsely_certified(setup):
    _, _, reg, calls = setup(lambda _: httpx.Response(200, json=recommendations(type='raw')))
    r = reg.execute_tool(REC, {'artist_type': 'similar'})
    assert not r['ok'] and r['error_category'] == 'resource'
    assert calls[0].url.params['artist_type'] == 'similar'


@pytest.mark.parametrize('module', ['brainz', 'music_tools', 'discovery', 'router'])
def test_no_regex_in_changed_modules(module):
    tree = ast.parse((ROOT / 'src' / 'code' / f'{module}.py').read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split('.')[0] not in {'re', 'regex'} for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or '').split('.')[0] not in {'re', 'regex'}


@pytest.mark.parametrize('prompt,initial,required', [
    ('Are there new releases from artists in my ListenBrainz listening history?', 'listening', {'discovery', 'listening'}),
    ('What other artists collaborated with Charlie Christian? Check MusicBrainz artist relationships.', 'history', {'catalog', 'history'}),
    ('Recommend five recordings based on my listening tastes.', 'listening', {'discovery', 'catalog', 'listening'}),
])
def test_discovery_router_keeps_required_schemas(prompt, initial, required):
    from router import ToolRouter
    router = ToolRouter(lambda _: json.dumps({'domains': [initial]}))
    decision = router.route(prompt)
    assert required <= {domain.value for domain in decision.domains}
    available = {d['name'] for d in router.filter_tools(tool_definitions() + music_definitions(), decision)}
    if 'catalog' in required:
        assert REL in available and 'verify_recordings' in available
    if 'discovery' in required:
        assert FRESH in available and REC in available
    assert 'create_playlist' not in available


@pytest.mark.parametrize('prompt,initial,expected', [
    ('Recommend new releases', ['discovery'], ['discovery']),
    ('Recommend upcoming albums', ['discovery'], ['discovery']),
    ('Recommend new releases based on my listening tastes', ['discovery'], ['discovery', 'listening']),
    ('Recommend new releases and verify recording MBIDs', ['discovery'], ['discovery', 'catalog']),
    ('Recommend new releases', ['discovery', 'catalog'], ['discovery', 'catalog']),
    ('Recommend five recordings based on my listening tastes', ['listening'], ['listening', 'discovery', 'catalog']),
])
def test_release_only_recommendations_do_not_expand_catalog(prompt, initial, expected):
    from router import ToolRouter
    decision = ToolRouter(lambda _: json.dumps({'domains': initial})).route(prompt)
    assert [domain.value for domain in decision.domains] == expected
    assert not decision.fallback
