"""Offline response-contract tests and opt-in live ListenBrainz diagnostics."""
import os
import sys
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')
sys.path.insert(0, str(ROOT / 'src' / 'code'))
from brainz import BrainzTools  # noqa: E402
from tool_result import ToolFailure  # noqa: E402

ARTIST = {'artist_name': 'Fixture artist', 'artist_mbid': '11111111-1111-4111-8111-111111111111', 'listen_count': 12}


@pytest.mark.parametrize('status,body,available,artists', [
    (200, {'payload': {'artists': [ARTIST]}}, True, [ARTIST]),
    (204, None, False, []),
    (200, {'payload': {'artists': []}}, True, []),
])
def test_stats_response_contract(status, body, available, artists):
    def handler(request):
        assert request.url.path == '/1/stats/user/fixture-user/artists'
        assert request.url.params['range'] == 'all_time'
        assert request.url.params['count'] == '5'
        return httpx.Response(status, json=body) if body is not None else httpx.Response(status)

    brainz = object.__new__(BrainzTools)
    with httpx.Client(base_url='https://api.listenbrainz.org/1/', transport=httpx.MockTransport(handler)) as client:
        brainz._lb = client
        result = brainz.listenbrainz_top_artists('fixture-user', count=5)
    assert result['available'] is available
    assert result['artists'] == artists


def test_empty_http_200_stats_is_malformed_not_unavailable():
    def handler(request):
        assert request.url.path == '/1/stats/user/fixture-user/artists'
        return httpx.Response(200, json={})

    brainz = object.__new__(BrainzTools)
    with httpx.Client(base_url='https://api.listenbrainz.org/1/', transport=httpx.MockTransport(handler)) as client:
        brainz._lb = client
        with pytest.raises(ToolFailure) as caught:
            brainz.listenbrainz_top_artists('fixture-user', count=5)
    assert caught.value.category == 'fatal'
    assert 'invalid payload' in str(caught.value)


def mapped_count(artists):
    count = 0
    for artist in artists:
        values = artist.get('artist_mbids') or []
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list):
            continue
        ids = [*values]
        if artist.get('artist_mbid'):
            ids.append(artist['artist_mbid'])
        for value in ids:
            try:
                UUID(str(value))
            except (ValueError, TypeError):
                continue
            count += 1
            break
    return count


def test_mapped_count_accepts_actual_singular_schema():
    assert mapped_count([ARTIST, {'artist_mbid': None},
                         {'artist_mbids': [ARTIST['artist_mbid']]},
                         {'artist_mbid': 'invalid'}]) == 2


@pytest.fixture
def live_user():
    if os.getenv('RUN_LISTENBRAINZ_LIVE') != '1':
        pytest.skip('Set RUN_LISTENBRAINZ_LIVE=1')
    user = os.getenv('LISTENBRAINZ_USER', '').strip()
    assert user, 'LISTENBRAINZ_USER is not configured'
    assert os.getenv('MUSICBRAINZ_CONTACT'), 'MUSICBRAINZ_CONTACT is not configured'
    return user


@pytest.mark.parametrize('period', ['week', 'month', 'year', 'all_time'])
def test_live_stats_raw_vs_wrapper(live_user, period):
    with httpx.Client(base_url='https://api.listenbrainz.org/1/', timeout=30) as client:
        response = client.get(f'stats/user/{live_user}/artists', params={'range': period, 'count': 25})
    print(f'\n{period}: raw HTTP {response.status_code}')
    assert response.status_code in (200, 204), 'Unexpected statistics HTTP status'
    if response.status_code == 200:
        payload = response.json().get('payload')
        assert isinstance(payload, dict), 'Malformed HTTP 200 statistics payload'
        artists = payload.get('artists')
        assert isinstance(artists, list), 'Missing or malformed artist statistics'
    else:
        artists = []
    with BrainzTools() as brainz:
        result = brainz.listenbrainz_top_artists(live_user, count=25, time_range=period)
    print(f'raw artists={len(artists)}, mapped={mapped_count(artists)}; wrapper artists={len(result["artists"])}, available={result["available"]}')
    assert result['available'] == (response.status_code == 200)
    assert bool(result['artists']) == bool(artists), 'Raw API and wrapper disagree (or statistics changed between calls)'
    assert mapped_count(result['artists']) == mapped_count(artists), 'Mapped artist counts differ (or statistics changed)'
    if not artists or not mapped_count(artists):
        pytest.skip(f'{period}: provider returned no mapped artist statistics (HTTP {response.status_code})')


def test_live_recent_listens(live_user):
    with httpx.Client(base_url='https://api.listenbrainz.org/1/', timeout=30) as client:
        count = client.get(f'user/{live_user}/listen-count')
        recent = client.get(f'user/{live_user}/listens', params={'count': 5})
    print(f'\nlisten-count HTTP={count.status_code}; recent listens HTTP={recent.status_code}')
    assert count.status_code == 200
    assert recent.status_code == 200
    listens = (recent.json().get('payload') or {}).get('listens', [])
    print(f'Recent listens returned: {len(listens)}')
    assert listens, 'No recent listening records returned'


def test_live_preference_range_fallback(live_user):
    """At least one usable range is required for this account's live golden request."""
    from history_preferences import HistoryPreferences, TOOL
    prefs = HistoryPreferences(live_user)
    with BrainzTools() as brainz:
        while (args := prefs.arguments()) is not None:
            prefs.observe(args, brainz.execute_tool(TOOL, args))
    print('Preference fallback:', prefs.summary())
    assert prefs.status == 'available', prefs.summary()
    assert prefs.time_range in ('all_time', 'year', 'month', 'week')
    assert prefs.counts
