"""Playlist metadata/detail separation; no live service or write in unit fixtures."""
import importlib.util
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/code'))
from playlist_access import DETAIL_TOOL, PlaylistResponseError, get_playlist_contents, metadata_only

PID = '11111111-1111-4111-8111-111111111111'
RID = '22222222-2222-4222-8222-222222222222'
PID2 = '33333333-3333-4333-8333-333333333333'
TITLE = '[Encore] Fixture Jazz Clarinet Recordings'
URL = f'https://listenbrainz.org/playlist/{PID}'


def entry(title=TITLE, mid=PID):
    return {'playlist': {'title': title, 'identifier': f'https://listenbrainz.org/playlist/{mid}', 'track': []}}


def track():
    return {'title': 'Fixture Recording', 'creator': 'Fixture Artist', 'duration': 180000,
            'identifier': [f'https://musicbrainz.org/recording/{RID}']}


class Music:
    def __init__(self, tracks=None, listing=None):
        self.listing = [entry()] if listing is None else listing
        self.raw = {'playlist': {'title': TITLE, 'identifier': URL, 'track': [track()] if tracks is None else tracks}}
        self.calls = []
    def find_playlists(self, *, limit):
        assert limit == 25
        self.calls.append('listing')
        return {'playlists': self.listing}
    def _get(self, path, params):
        assert path == f'playlist/{PID}'
        assert params == {'fetch_metadata': 'true'}
        self.calls.append('detail')
        return self.raw


def test_metadata_only_does_not_mutate_raw_or_claim_empty():
    result = {'ok': True, 'data': {'playlists': [entry()]}}
    output = metadata_only(result)
    assert output['data']['contents_loaded'] is False
    assert output['data']['playlists'][0]['playlist']['playlist_mbid'] == PID
    assert 'track' not in output['data']['playlists'][0]['playlist']
    assert result['data']['playlists'][0]['playlist']['track'] == []


def test_failed_listing_unchanged():
    failed = {'ok': False, 'error_category': 'transient'}
    assert metadata_only(failed) == failed


def test_malformed_listing_rejected():
    with pytest.raises(PlaylistResponseError): metadata_only({'ok': True, 'data': {}})


def test_details_actual_recording():
    music = Music()
    result = get_playlist_contents(music, playlist_mbid=PID)
    assert result['contents_loaded'] and result['total_tracks'] == 1
    assert result['tracks'] == [{'position': 1, 'recording_mbid': RID, 'title': 'Fixture Recording', 'artist': 'Fixture Artist', 'duration_ms': 180000}]
    assert result['source'] == URL and music.calls == ['detail']


def test_only_detail_can_establish_empty():
    result = get_playlist_contents(Music([]), playlist_mbid=PID)
    assert result['total_tracks'] == 0 and result['contents_loaded'] is True


def test_title_resolution_ignores_prefix_and_case():
    music = Music()
    result = get_playlist_contents(music, playlist_title='fixture jazz clarinet recordings')
    assert result['playlist_mbid'] == PID and music.calls == ['listing', 'detail']


def test_typo_suggests_candidate_without_silent_selection():
    music = Music()
    result = get_playlist_contents(music, playlist_title='Fixture Jazz Calrinet Recordings')
    assert result['resolution_status'] == 'title_not_found'
    assert result['candidates'] == [{'title': TITLE, 'playlist_mbid': PID}]
    assert 'total_tracks' not in result and music.calls == ['listing']


def test_duplicate_title_requires_disambiguation():
    music = Music(listing=[entry(), entry(TITLE, PID2)])
    result = get_playlist_contents(music, playlist_title=TITLE)
    assert result['resolution_status'] == 'ambiguous_title' and len(result['candidates']) == 2
    assert music.calls == ['listing']


def test_pagination_preserves_count_and_position():
    result = get_playlist_contents(Music([track() for _ in range(31)]), playlist_mbid=PID, offset=10, limit=20)
    assert result['total_tracks'] == 31 and result['returned'] == 20 and result['has_more']
    assert result['tracks'][0]['position'] == 11 and result['tracks'][-1]['position'] == 30


def test_offset_beyond_end_does_not_claim_empty_playlist():
    result = get_playlist_contents(Music(), playlist_mbid=PID, offset=10)
    assert result['total_tracks'] == 1 and not result['tracks'] and not result['has_more']


@pytest.mark.parametrize('raw', [{}, {'playlist': {}}, {'playlist': {'track': None}}, {'playlist': {'track': ['bad']}}, {'playlist': {'track': [], 'identifier': f'https://listenbrainz.org/playlist/{PID2}'}}])
def test_bad_response_not_empty(raw):
    music = Music(); music.raw = raw
    with pytest.raises(PlaylistResponseError): get_playlist_contents(music, playlist_mbid=PID)


def test_missing_track_metadata_not_invented():
    result = get_playlist_contents(Music([{}]), playlist_mbid=PID)
    assert result['total_tracks'] == 1 and result['tracks'][0]['recording_mbid'] is None
    assert result['tracks'][0]['title'] is None


@pytest.mark.parametrize('kwargs', [{}, {'playlist_mbid': PID, 'playlist_title': TITLE}, {'playlist_mbid': 'invalid'}, {'playlist_mbid': PID, 'limit': 26}, {'playlist_mbid': PID, 'offset': -1}])
def test_invalid_arguments(kwargs):
    music = Music()
    with pytest.raises(ValueError): get_playlist_contents(music, **kwargs)
    assert not music.calls


def test_detail_refetches_changed_membership():
    music = Music([])
    assert get_playlist_contents(music, playlist_mbid=PID)['total_tracks'] == 0
    music.raw['playlist']['track'].append(track())
    assert get_playlist_contents(music, playlist_mbid=PID)['total_tracks'] == 1
    assert music.calls == ['detail', 'detail']


def test_full_agent_list_then_detail(tmp_path, monkeypatch):
    if importlib.util.find_spec('brainz') is None:
        pytest.skip('requires full Encore checkout')
    from agent import EncoreAgent
    from music_tools import MusicTools
    from router import ToolRouter
    from runtime_modes import FixtureWikipedia
    from tracing import Trace
    from account_access import action

    class Provider:
        def __init__(self): self.calls = []
        def _get(self, service, path, params=None):
            assert service == 'ListenBrainz'
            self.calls.append(path)
            if path == 'user/fixture-user/playlists': return {'playlists': [entry()]}
            if path == f'playlist/{PID}': return {'playlist': {'title': TITLE, 'identifier': URL, 'track': [track()]}}
            raise AssertionError(path)
        def execute_tool(self, *args): raise AssertionError('Unexpected provider tool')

    class Local:
        model = 'fixture'
        def chat(self, messages, *, tools):
            names = {x['function']['name'] for x in tools}
            assert DETAIL_TOOL in names
            assert 'find_playlists' in names
            last = messages[-1]
            if last.get('role') == 'tool' and last.get('tool_name') == DETAIL_TOOL:
                assert 'Fixture Recording' in last['content']
                return action('final_answer', {'status': 'answered', 'answer': 'Fixture Recording by Fixture Artist', 'confidence': 'high', 'sources': [URL]})
            return action(DETAIL_TOOL, {'playlist_mbid': PID})

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LISTENBRAINZ_USER', 'fixture-user')
    provider = Provider()
    music = MusicTools(provider, memory_path=tmp_path/'memory.sqlite3', user_id='fixture-user')
    def approval(*args): raise AssertionError('Reads must not require approval')
    with EncoreAgent(local=Local(), brainz=provider, music=music,
                     wikipedia=FixtureWikipedia(), router=ToolRouter(lambda _: '{"domains":["library"]}'),
                     approve=approval, validator=False) as agent:
        agent.trace = Trace(tmp_path/'traces')
        first = agent.ask('Can you view the playlists on my ListenBrainz account?', allow_cloud=False)
        assert 'Fixture Jazz Clarinet Recordings' in first.answer
        second = agent.ask('What are the recordings in the Jazz Calrinet Recordings playlist on my account?', allow_cloud=False)
        assert second.status.value == 'answered'
        assert [e['tool'] for e in second.tool_log] == [DETAIL_TOOL, 'final_answer']
        assert 'Fixture Recording' in second.answer
        assert provider.calls == ['user/fixture-user/playlists', f'playlist/{PID}']
    music.close()
