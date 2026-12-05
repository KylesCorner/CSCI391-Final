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
TIME_RANGE = 'all_time'
STATISTICS_RANGES = ('all_time', 'year', 'month', 'week')
RANGE_LABELS = {'all_time': 'all-time', 'year': 'yearly', 'month': 'monthly', 'week': 'weekly'}
FALLBACK_STATUSES = frozenset({'pending', 'empty_history', 'no_mapped_artists', 'malformed_json'})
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


def _is_malformed_statistics_json(result):
    """Only recover from a confirmed read-side JSON decoding failure.

    A generic fatal error, HTTP error, or mismatched response contract must
    not be treated as missing statistics. Keep the global error category.
    """
    details = result.get('error_details')
    if not isinstance(details, dict):
        return False
    status = details.get('status_code')
    return (details.get('service') == 'ListenBrainz'
            and details.get('operation') == 'read'
            and details.get('exception_type') == 'JSONDecodeError'
            and result.get('error_category') == 'fatal'
            and (status is None or (type(status) is int and 200 <= status < 300)))


class HistoryPreferences:
    def __init__(self, username=None, *, initial_range=TIME_RANGE):
        value = os.getenv('LISTENBRAINZ_USER', '') if username is None else username
        self.username = value.strip() if isinstance(value, str) else ''
        if any(c in self.username for c in '/?#'):
            self.username = ''
        self.status = 'pending' if self.username else 'missing_configuration'
        self.counts = {}
        self.names = {}
        self.genres = {}
        if initial_range not in STATISTICS_RANGES:
            raise ValueError('Unsupported statistics range')
        self.ranges = STATISTICS_RANGES[STATISTICS_RANGES.index(initial_range):]
        self.attempts = []
        self.time_range = None  # Only set after usable data is accepted.

    def arguments(self):
        # Each range is attempted at most once. A confirmed malformed JSON
        # response is eligible for range fallback; other provider/contract
        # errors are terminal. Never retry the same range in this controller.
        if self.status not in FALLBACK_STATUSES or len(self.attempts) >= len(self.ranges):
            return None
        return {'username': self.username, 'count': COUNT, 'time_range': self.ranges[len(self.attempts)]}

    def range_label(self):
        return RANGE_LABELS.get(self.time_range, 'unknown-range')

    def observe(self, arguments, result):
        # Only the next configured-account range may be accepted. Never merge
        # overlapping ranges or count data from another user.
        expected = self.arguments()
        if expected is None:
            return
        if arguments != expected:
            self.status = 'invalid_response'
            return
        period = expected['time_range']
        attempt = {'time_range': period, 'status': 'pending'}
        self.attempts.append(attempt)
        if not result.get('ok'):
            self.status = attempt['status'] = (
                'malformed_json' if _is_malformed_statistics_json(result) else 'provider_error'
            )
            return
        data = result.get('data')
        if not isinstance(data, dict) or data.get('username') != self.username or data.get('time_range') != period:
            self.status = attempt['status'] = 'invalid_response'
            return
        rows = data.get('artists')
        if not isinstance(rows, list):
            self.status = attempt['status'] = 'invalid_response'
            return
        if not data.get('available') or not rows:
            self.status = attempt['status'] = 'empty_history'
            return
        for row in rows[:COUNT]:
            if not isinstance(row, dict):
                continue
            ids = row.get('artist_mbids')
            if ids is None:
                ids = []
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
        self.status = attempt['status'] = 'available' if self.counts else 'no_mapped_artists'
        if self.counts:
            self.time_range = period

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
        return {'status': self.status, 'mapped_artists': len(self.counts), 'time_range': self.time_range, 'attempted_ranges': [dict(a) for a in self.attempts], 'requested_top_artists': COUNT, 'profile_artists_with_genres': sum(bool(self.genres.get(a)) for a in self.profile_ids())}

    def limitation(self):
        if self.arguments() is not None and self.attempts:
            return 'Statistics-range fallback did not complete within the execution budget.'
        return {
            'missing_configuration': 'LISTENBRAINZ_USER is not configured.',
            'provider_error': 'The ListenBrainz top-artists request failed; its cause is not established.',
            'malformed_json': 'ListenBrainz returned malformed JSON for the last attempted statistics range; no usable preference profile was obtained.',
            'empty_history': 'No usable top-artist statistics were returned for the attempted ranges; this does not establish an empty listening history.',
            'no_mapped_artists': 'No top-artist rows contained usable artist MBIDs and listen counts.',
            'invalid_response': 'ListenBrainz returned an unexpected account, range, or response format.',
            'pending': 'The ListenBrainz preference read did not complete.',
        }.get(self.status, 'No verified historical artist had a direct MBID match or a shared catalog genre with the sampled top artists.')
