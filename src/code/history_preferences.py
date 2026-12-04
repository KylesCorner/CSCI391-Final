"""Read-only, bounded ListenBrainz taste evidence for historical playlists.

Names are discovery hints only. Direct evidence requires a matching artist
MBID; indirect evidence requires an exact catalog genre shared with a sampled
top artist from a successfully returned, configured-account response.
"""
from __future__ import annotations

import os
import re
from uuid import UUID

TOOL = 'listenbrainz_top_artists'
COUNT = 25
TIME_RANGE = 'month'
DEFAULT_PLAYLIST_SIZE = 3
GENRE_PROFILE_LIMIT = 3
GENRE_TOOL = "musicbrainz_lookup_artist"


def requested_personalization(prompt):
    if re.search(r"\b(?:without|avoid|do not use|don't use|no)\s+(?:my\s+)?(?:listenbrainz|personalization)\b", prompt, re.I):
        return False
    return bool(re.search(r'\bmy (?:listenbrainz )?(?:tastes|preferences|listening history|history|top artists|listening habits)\b|\bpersonaliz(?:ed|e|ation)\b|\bbased on (?:my )?listenbrainz\b', prompt, re.I))


def _name(value):
    return ' '.join(value.replace('_', ' ').casefold().split()) if isinstance(value, str) else ''


def _mbid(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


class HistoryPreferences:
    def __init__(self, username=None):
        value = os.getenv('LISTENBRAINZ_USER', '') if username is None else username
        self.username = value.strip() if isinstance(value, str) else ''
        if any(c in self.username for c in '/?#'):
            self.username = ''
        self.status = 'pending' if self.username else 'missing_configuration'
        self.counts = {}
        self.names = {}
        self.genres = {}

    def arguments(self):
        return {'username': self.username, 'count': COUNT, 'time_range': TIME_RANGE}

    def observe(self, arguments, result):
        # The controller permits one configured-account read. Never accept data
        # from another user, range, sitewide statistics, or model-generated text.
        if self.status != 'pending':
            return
        if arguments != self.arguments():
            self.status = 'invalid_response'
            return
        if not result.get('ok'):
            self.status = 'provider_error'
            return
        data = result.get('data')
        if not isinstance(data, dict) or data.get('username') != self.username or data.get('time_range') != TIME_RANGE:
            self.status = 'invalid_response'
            return
        rows = data.get('artists')
        if not isinstance(rows, list):
            self.status = 'invalid_response'
            return
        if not data.get('available') or not rows:
            self.status = 'empty_history'
            return
        for row in rows[:COUNT]:
            if not isinstance(row, dict):
                continue
            ids = row.get('artist_mbids', [])
            if not isinstance(ids, list):
                continue
            ids = [*ids]
            if row.get('artist_mbid'):
                ids.append(row['artist_mbid'])
            # Aggregate rows spanning multiple identities cannot be attributed
            # to one artist. Missing/invalid IDs never become name-only proof.
            parsed = {_mbid(x) for x in ids}
            if len(parsed) != 1 or None in parsed:
                continue
            mbid = next(iter(parsed))
            count = row.get('listen_count')
            if type(count) is not int or count <= 0:
                continue
            self.counts[mbid] = max(count, self.counts.get(mbid, 0))
            name = _name(row.get('artist_name'))
            if name:
                self.names.setdefault(name, set()).add(mbid)
        self.status = 'available' if self.counts else 'no_mapped_artists'

    def hint(self, title):
        return max((self.counts[mbid] for mbid in self.names.get(_name(title), ())), default=0)

    def score(self, mbid):
        return self.counts.get(_mbid(mbid), 0)

    def profile_ids(self):
        return sorted(self.counts, key=lambda mbid: (-self.counts[mbid], mbid))[:GENRE_PROFILE_LIMIT]

    def observe_genres(self, arguments, result):
        mbid = _mbid(arguments.get('mbid'))
        data = result.get('data') if result.get('ok') else None
        if not mbid or not isinstance(data, dict) or _mbid(data.get('mbid')) != mbid:
            return
        values = data.get('genres')
        if not isinstance(values, list):
            return
        # Catalog genre labels only, not free-text tags or model guesses.
        self.genres[mbid] = {_name(x) for x in values if isinstance(x, str) and _name(x)}

    def genre_hint(self, text):
        text = _name(text)
        return sum(self.counts[mbid] for mbid in self.profile_ids()
                   if any(re.search(r'(?<!\w)' + re.escape(label) + r'(?!\w)', text)
                          for label in self.genres.get(mbid, ())))

    def has_genre_profile(self):
        return any(self.genres.get(mbid) for mbid in self.profile_ids())

    def match(self, mbid):
        direct = self.score(mbid)
        if direct:
            return (2, direct, (), 0)
        target = self.genres.get(_mbid(mbid), set())
        shared, supporters = set(), []
        for artist in self.profile_ids():
            overlap = target & self.genres.get(artist, set())
            if overlap:
                shared.update(overlap)
                supporters.append(artist)
        if supporters:
            return (1, sum(self.counts[a] for a in supporters), tuple(sorted(shared)), len(supporters))
        return (0, 0, (), 0)

    def summary(self):
        return {'status': self.status, 'mapped_artists': len(self.counts), 'time_range': TIME_RANGE, 'requested_top_artists': COUNT, 'profile_artists_with_genres': sum(bool(self.genres.get(a)) for a in self.profile_ids())}

    def limitation(self):
        return {
            'missing_configuration': 'LISTENBRAINZ_USER is not configured.',
            'provider_error': 'The ListenBrainz top-artists request failed; its cause is not established.',
            'empty_history': 'ListenBrainz returned no available top-artist history.',
            'no_mapped_artists': 'No top-artist rows contained usable artist MBIDs and listen counts.',
            'invalid_response': 'ListenBrainz returned an unexpected account, range, or response format.',
            'pending': 'The ListenBrainz preference read did not complete.',
        }.get(self.status, 'No verified historical artist had a direct MBID match or a shared catalog genre with the sampled top artists.')
