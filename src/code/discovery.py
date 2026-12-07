"""Bounded discovery evidence adapters. No text-pattern intent parser or writes."""
from datetime import date
from math import isfinite
from urllib.parse import quote
from uuid import UUID

from provider_retry import NoContent
from tool_result import ToolFailure


def _bad(message):
    raise ToolFailure(message, 'fatal')


def _id(value, message):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        _bad(message)


def _text(value, message):
    if not isinstance(value, str) or not value.strip():
        _bad(message)
    return value


def artist_relationships(raw, artist_id, limit):
    """Keep direct artist links, not inferred co-performers or URL relationships."""
    if not isinstance(raw, dict) or raw.get('id') != artist_id:
        _bad('MusicBrainz returned a mismatched artist identity')
    artist = _text(raw.get('name'), 'MusicBrainz returned an invalid artist name')
    rows = raw.get('relations')
    if not isinstance(rows, list):
        _bad('MusicBrainz returned invalid artist relationships')
    result = []
    for row in rows:
        if not isinstance(row, dict):
            _bad('MusicBrainz returned an invalid relationship row')
        if not isinstance(row.get('target-type'), str):
            _bad('MusicBrainz returned an invalid relationship target type')
        if row['target-type'] != 'artist':
            continue
        target = row.get('artist')
        if not isinstance(target, dict):
            _bad('MusicBrainz returned an invalid related artist')
        target_id = _id(target.get('id'), 'MusicBrainz returned an invalid related artist ID')
        name = _text(target.get('name'), 'MusicBrainz returned an invalid related artist name')
        kind = _text(row.get('type'), 'MusicBrainz returned an invalid relationship type')
        direction = row.get('direction')
        if direction not in ('forward', 'backward'):
            _bad('MusicBrainz returned an invalid relationship direction')
        attributes = row.get('attributes', [])
        if not isinstance(attributes, list) or any(not isinstance(x, str) for x in attributes):
            _bad('MusicBrainz returned invalid relationship attributes')
        result.append({'artist_mbid': target_id, 'artist_name': name,
                       'relationship_type': kind, 'direction': direction,
                       'begin': row.get('begin'), 'end': row.get('end'),
                       'attributes': attributes})
    return {'artist_mbid': artist_id, 'artist_name': artist, 'relationships': result[:limit],
            'returned': min(len(result), limit), 'total_relationships': len(result),
            'truncated': len(result) > limit,
            'source_url': f'https://musicbrainz.org/artist/{artist_id}/relationships',
            'warning': 'Direct documented artist relationships only. Membership, personal or professional links do not by themselves prove a shared recording; missing links do not prove no collaboration.'}


def fresh_releases(read, *, username=None, days=14, limit=5, release_date=None,
                   scope='personal', past=True, future=True, resolve_username):
    """User-scoped by default. Sitewide reads require an explicit scope."""
    if type(days) is not int or not 1 <= days <= 90:
        raise ValueError('days must be 1–90')
    if type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError('limit must be 1–25')
    if scope not in ('personal', 'sitewide'):
        raise ValueError('scope must be personal or sitewide')
    if type(past) is not bool or type(future) is not bool or not (past or future):
        raise ValueError('past and future must be booleans; enable at least one')
    params = {'days': days, 'sort': 'release_date', 'past': str(past).lower(), 'future': str(future).lower()}
    if scope == 'personal':
        if release_date is not None:
            raise ValueError('release_date is supported only for explicit sitewide scope')
        username = resolve_username(username)
        path = f'user/{quote(username, safe="")}/fresh_releases'
    else:
        if username is not None:
            raise ValueError('sitewide scope must not include a username')
        path = 'explore/fresh-releases/'
        params['release_date'] = date.fromisoformat(release_date).isoformat() if release_date is not None else date.today().isoformat()
    raw = read(path, params)
    if isinstance(raw, NoContent):
        return {'scope': scope, 'username': username, 'days': days, 'available': False,
                'releases': [], 'returned': 0, 'warning': 'Provider release data unavailable.'}
    # The documented endpoint returns a list. Accept the explicit legacy envelope, not arbitrary missing fields.
    if isinstance(raw, dict) and isinstance(raw.get('payload'), dict):
        raw = raw['payload'].get('releases')
    if not isinstance(raw, list):
        _bad('ListenBrainz returned invalid fresh-release data')
    rows, seen = [], set()
    pivot = date.fromisoformat(params['release_date']) if scope == 'sitewide' else date.today()
    for row in raw:
        if not isinstance(row, dict):
            _bad('ListenBrainz returned an invalid fresh-release row')
        mbid = _id(row.get('release_mbid'), 'ListenBrainz returned an invalid release MBID')
        artist = _text(row.get('artist_credit_name'), 'ListenBrainz returned an invalid release artist')
        title = _text(row.get('release_name'), 'ListenBrainz returned an invalid release name')
        released = row.get('release_date')
        if released is not None:
            try:
                if not isinstance(released, str) or date.fromisoformat(released).isoformat() != released:
                    raise ValueError
            except (TypeError, ValueError):
                _bad('ListenBrainz returned an invalid release date')
        if mbid in seen:
            continue
        seen.add(mbid)
        rows.append({'release_mbid': mbid, 'artist_credit_name': artist, 'release_name': title,
                     'release_date': released, 'relative_to_pivot': (
                         'unknown' if released is None else 'future' if date.fromisoformat(released) > pivot else
                         'past' if date.fromisoformat(released) < pivot else 'same_day'),
                     'source_url': f'https://musicbrainz.org/release/{mbid}'})
    return {'scope': scope, 'username': username, 'days': days, 'available': True,
            'releases': rows[:limit], 'returned': min(len(rows), limit),
            'pivot_date': pivot.isoformat(), 'total_distinct_provider_releases': len(rows), 'truncated': len(rows) > limit,
            'warning': 'Provider-selected recent and upcoming releases, not proof of complete listening history or that a release is already available.'}


def recommendation_rows(raw, username, count, requested_type=None):
    if isinstance(raw, NoContent):
        return {'username': username, 'artist_type': None, 'available': False, 'recordings': [],
                'warning': 'ListenBrainz has not generated recommendations. Do not substitute sitewide popularity as personalized evidence.'}
    payload = raw.get('payload') if isinstance(raw, dict) else None
    if not isinstance(payload, dict) or not isinstance(payload.get('mbids'), list):
        _bad('ListenBrainz returned invalid recommendation data')
    returned_user = payload.get('user_name')
    if returned_user is not None and (not isinstance(returned_user, str) or returned_user.casefold() != username.casefold()):
        _bad('ListenBrainz returned recommendations for a different account')
    if payload.get('entity', 'recording') != 'recording':
        _bad('ListenBrainz returned a different recommendation entity')
    actual_type = payload.get('type')
    if actual_type is not None and not isinstance(actual_type, str):
        _bad('ListenBrainz returned an invalid recommendation type')
    if requested_type is not None and actual_type != requested_type:
        raise ToolFailure('Provider did not confirm the requested recommendation type', 'resource')
    rows, seen = [], set()
    for row in payload['mbids']:
        if not isinstance(row, dict):
            _bad('ListenBrainz returned an invalid recommendation row')
        mbid = _id(row.get('recording_mbid'), 'ListenBrainz returned an invalid recommendation MBID')
        score = row.get('score')
        if score is not None and (type(score) not in (int, float) or not isfinite(score)):
            _bad('ListenBrainz returned an invalid recommendation score')
        if mbid not in seen:
            rows.append({'recording_mbid': mbid, 'score': score})
            seen.add(mbid)
    return {'username': username, 'artist_type': actual_type, 'available': True,
            'recordings': rows[:count], 'returned': min(count, len(rows)),
            'last_updated': payload.get('last_updated'),
            'warning': 'Personalized candidate MBIDs only. Use verify_recordings before naming recordings. Scores are provider rankings, not calibrated probabilities.'}
