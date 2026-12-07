"""Final-answer gate for explicitly requested own-account seven-day exclusions.

Uses current-turn evidence only. Model selects candidates using source MBIDs;
final rendering is deterministic and cannot retain unsupported draft claims.
No regex, no additional provider calls, no permission to write.
"""
from __future__ import annotations

import os
from uuid import UUID
from urllib.parse import urlsplit
from execution import RunStatus
from listening_history import WINDOW_SECONDS

CHECK = 'listenbrainz_check_recent_recordings'
VERIFY = frozenset({'verify_recordings', 'musicbrainz_lookup_recording'})
NUMBERS = dict(zip('one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split(), range(1, 21)))


def _words(text):
    return ' '.join(''.join(c if c.isalnum() or c == "'" else ' ' for c in text.casefold().replace('’', "'")).split()).split()


def requested_count(prompt):
    """Recognize the explicit supported request class, not arbitrary negation."""
    tokens = _words(prompt)
    if not set(tokens) & {'recordings', 'recording', 'tracks', 'track', 'songs', 'song'}:
        return None
    if not set(tokens) & {'find', 'recommend', 'suggest', 'list', 'show', 'give'}:
        return None
    if not any(t in tokens for t in ('i', 'my')):
        return None
    text = ' ' + ' '.join(tokens) + ' '
    windows = ('last seven days', 'last 7 days', 'past seven days', 'past 7 days')
    negative = ('not played', 'not listened to', "haven't played", "haven't listened to", "didn't play", "didn't listen to", 'not play', 'not listen to')
    if not any(' '+w+' ' in text for w in windows) or not any(' '+n+' ' in text for n in negative):
        return None
    # Count belongs to the recommendation prefix, never the duration.
    for token in tokens[:next((i for i, t in enumerate(tokens) if t in {'recording','recordings','song','songs','track','tracks'}), len(tokens))]:
        count = NUMBERS.get(token)
        if count is None and token.isascii() and token.isdecimal() and len(token) <= 2:
            count = int(token)
        if count is not None and count >= 1:
            return count
    return 5


def _uuid(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def _source_id(value):
    direct = _uuid(value)
    if direct:
        return direct
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value)
        parts = parsed.path.strip('/').split('/')
        if (parsed.scheme in ('https', 'http') and parsed.netloc.casefold() in ('musicbrainz.org', 'www.musicbrainz.org')
                and len(parts) == 2 and parts[0] == 'recording'):
            return _uuid(parts[1])
    except ValueError:
        pass
    return None


def _norm(value):
    return ' '.join(value.casefold().split()) if isinstance(value, str) else ''


def _identity(row):
    if not isinstance(row, dict):
        return None
    mid = _uuid(row.get('mbid'))
    title, artist = row.get('title'), row.get('artist')
    if mid and _norm(title) and _norm(artist):
        return mid, title, artist
    return None


def certificates(log, account):
    """Join prior verified catalog identities to the latest valid check.

    A check against a different account, altered metadata, or incomplete window
    cannot qualify a candidate. A later failed/rejected check invalidates that
    candidate's previous certificate. No prior conversation evidence is used.
    """
    verified, eligible = {}, {}
    if not account:
        return eligible
    for row in log:
        name = row.get('tool')
        result = row.get('result') or {}
        data = result.get('data')
        args = row.get('arguments') or {}
        if name in VERIFY and result.get('ok') is True and isinstance(data, dict):
            rows = [data] if name == 'musicbrainz_lookup_recording' else data.get('recordings', [])
            if not isinstance(rows, list):
                continue
            requested_ids = args.get('recording_mbids')
            requested = {_uuid(args.get('mbid'))} if name == 'musicbrainz_lookup_recording' else {
                _uuid(v) for v in requested_ids if isinstance(v, str)} if isinstance(requested_ids, list) else set()
            for record in rows:
                identity = _identity(record)
                if identity and identity[0] in requested:
                    mid = identity[0]
                    if mid in verified and verified[mid] != identity:
                        eligible.pop(mid, None)
                    verified[mid] = identity
        if name != CHECK:
            continue
        candidates = args.get('candidates')
        if not isinstance(candidates, list):
            continue
        identities = [v for candidate in candidates if (v := _identity(candidate))]
        # Latest attempted check wins; never retain a stale positive certificate.
        for mid, _, _ in identities:
            eligible.pop(mid, None)
        if (result.get('ok') is not True or not isinstance(data, dict)
                or data.get('username') != account or data.get('window_complete') is not True
                or type(data.get('from_ts')) is not int or type(data.get('to_ts')) is not int
                or data['to_ts'] - data['from_ts'] != WINDOW_SECONDS
                or not isinstance(data.get('checks'), list)):
            continue
        statuses = {}
        for check in data['checks']:
            if isinstance(check, dict) and (mid := _uuid(check.get('mbid'))):
                statuses.setdefault(mid, []).append(check.get('status'))
        for mid, title, artist in identities:
            record = verified.get(mid)
            if (record and tuple(map(_norm, record[1:])) == (_norm(title), _norm(artist))
                    and statuses.get(mid) == ['not_found_in_scrobbles']):
                eligible[mid] = record
    return eligible


def enforce(result, count, *, account=None, trace=None, offline=False):
    if count is None or result.status not in {RunStatus.ANSWERED, RunStatus.LOW_CONFIDENCE}:
        return result
    # Do not replace safety-critical write/approval outcomes.
    if any((row.get('result', {}).get('error_details') or {}).get('outcome_unknown') is True for row in result.tool_log):
        return result
    account = os.getenv('LISTENBRAINZ_USER', '').strip() if account is None else account
    eligible = certificates(result.tool_log, account)
    selected = list(dict.fromkeys(mid for s in result.sources if (mid := _source_id(s))))
    rows = [eligible[mid] for mid in selected if mid in eligible][:min(count, 25)]
    rejected = sum(mid not in eligible for mid in selected)
    complete = len(rows) == count and not rejected and len(selected) == count
    if not rows:
        result.answer = ('I could not establish any selected recordings with both verified MusicBrainz identities '
                         'and a complete seven-day ListenBrainz scrobble check for your account. '
                         'I cannot certify the requested exclusion.')
        result.sources = []
    else:
        label = 'Synthetic fixture candidates' if offline else 'Selected candidates with verified recording identities'
        lines = [f'{label}: {len(rows)} of {count} requested. No matching scrobble was found in the checked seven-day window.']
        result.sources = []
        for i, (mid, title, artist) in enumerate(rows, 1):
            url = f'https://musicbrainz.org/recording/{mid}'
            # Render literal single-line catalog values, not model-provided prose.
            lines.append(f'{i}. {" ".join(title.split())} — {" ".join(artist.split())} ({url})')
            result.sources.append(url)
        if not complete:
            lines.append('The full requested selection was not certified; unsupported selections were omitted.')
        lines.append('This checks reported scrobbles by MBID or normalized title and artist, not actual playback. Genre and taste suitability remain model-selected, not independently verified. This is a read-only selection.')
        result.answer = '\n\n'.join(lines)
    if not complete or result.status == RunStatus.LOW_CONFIDENCE or result.confidence == 'low':
        result.status, result.confidence = RunStatus.LOW_CONFIDENCE, 'low'
    else:
        result.confidence = 'medium'
    if trace is not None:
        trace.emit('recent_exclusion_gate', requested=count, selected=len(selected), certified=len(rows),
                   rejected=rejected, status='pass' if complete else 'withheld_or_partial')
    return result
