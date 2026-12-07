"""Read-only diagnostics for historical evidence; replay without provider calls."""
from __future__ import annotations
from history_evidence import (HistoryEvidence, _biography_date, _source_text, _valid_mbid,
                              normalize, MIN_HISTORY_ARTIST_LIMIT)
from history_preferences import HistoryPreferences, TOOL as PREFERENCE_TOOL, STATISTICS_RANGES, TIME_RANGE
from history_composites import expand_history_log


def _data(entry):
    result = entry.get('result', {})
    value = result.get('data')
    return value if result.get('ok') and isinstance(value, dict) else {}


def _summary_reason(entry, key, title, month, day):
    result = entry['result']
    if not result.get('ok'):
        return 'MCP call failed: ' + str(result.get('error_category', 'unknown'))
    data = _data(entry)
    if normalize(data.get('title')) != key[0]:
        return 'Wrapper article title does not match candidate'
    inner = data.get('result')
    if isinstance(inner, dict) and inner.get('title') and normalize(inner['title']) != normalize(data.get('title')):
        return 'Returned article title does not match wrapper title'
    url = data.get('source_url')
    if not isinstance(url, str) or not url.startswith('https://en.wikipedia.org/wiki/'):
        return 'Missing or invalid Wikipedia source URL'
    texts = _source_text(data)
    if not texts:
        return 'No recognized summary/fact text in MCP response'
    if not any(_biography_date(t, title, key[1], month, day, key[2]) for t in texts):
        return 'Birth/death date pattern did not match; inspect the actual biography text'
    return 'Date pattern matched'


def history_report(month, day, log, *, genre=None, personalized=False, prompt=None):
    log = list(expand_history_log(log))
    preference_entry = next((entry for entry in log if entry['tool'] == PREFERENCE_TOOL), None)
    first_args = preference_entry.get('result', {}).get('effective_arguments', preference_entry.get('arguments', {})) if preference_entry else {}
    initial_range = first_args.get('time_range', TIME_RANGE)
    if initial_range not in STATISTICS_RANGES:
        initial_range = TIME_RANGE
    prefs = HistoryPreferences(username=first_args.get('username', ''), initial_range=initial_range) if personalized or preference_entry else None
    evidence = HistoryEvidence(month, day, genre=genre, preferences=prefs)
    if prompt is not None:
        evidence.configure(prompt)
    for entry in log:
        evidence.observe(entry['tool'], entry['result'].get('effective_arguments', entry.get('arguments', {})), entry['result'])
    matches = evidence.matched()
    selected = {}
    for event, record in matches:
        selected.setdefault((normalize(event['artist']), event['date'], event['kind']), []).append(record['mbid'])
    lines = [f'=== History evidence diagnostics ({month:02d}-{day:02d}) ===']
    if prefs is not None:
        lines.append(f'ListenBrainz preferences: {prefs.status}; mapped artists: {len(prefs.counts)}; selected range: {prefs.time_range or "none"}')
        for attempt in prefs.attempts:
            lines.append(f"  Statistics range {attempt['time_range']}: {attempt['status']}")
    feeds = [entry for entry in log if entry['tool'] == 'wikipedia_music_on_this_day']
    if not feeds:
        lines.append('Discovery: NOT CALLED')
    for entry in feeds:
        data = _data(entry)
        if not data:
            lines.append('Discovery: FAILED — ' + str(entry['result'].get('error_category', 'unknown')))
        else:
            lines.append(f"Discovery: {data.get('month')}/{data.get('day')}, {len(data.get('matches', []))} feed entries; {len(data.get('reserve_candidates', []))} reserve candidates")
            for event in data.get('matches', []):
                article = event.get('article') or {}
                title = article.get('title')
                key = (normalize(title), event.get('year'), event.get('type'))
                if key not in evidence.candidates:
                    lines.append(f"  Excluded feed entry: {title or '(no article title)'} [{event.get('type')}, {event.get('year')}] — not an accepted biographical candidate")
    for entry in log:
        if entry.get('result', {}).get('history_recovery'):
            lines.append(f"  Controller action: {entry['tool']} ({entry['result']['history_recovery']})")
    for key, title in evidence.candidates.items():
        lines.append(f'\nCandidate: {title} [{key[2]}, {key[1]}]')
        summaries = [entry for entry in log if entry['tool'] in {'wikipedia_summary', 'wikipedia_facts'} and (normalize(entry.get('arguments', {}).get('title')) == key[0] or normalize(_data(entry).get('title')) == key[0])]
        if not summaries:
            lines.append('  MCP: NOT CALLED for this article')
        for entry in summaries:
            lines.append(f"  {entry['tool']}: {_summary_reason(entry, key, title, month, day)}")
        lines.append('  Historical date: ' + ('PASS' if key in evidence.verified else 'FAIL — not verified' if summaries else 'NOT EVALUATED — biography not retrieved'))
        if key in evidence.verified and evidence.verified[key].get('date_source'):
            lines.append('  Date source: structured MusicBrainz person lifespan — ' + evidence.verified[key]['date_source'])
        if key[0] in evidence.identity_status:
            lines.append('  Identity resolution: ' + evidence.identity_status[key[0]])
        if genre:
            lines.append('  Genre (' + genre + '): ' + ('PASS' if evidence.genre_verified(key) else 'FAIL — not verified' if summaries else 'NOT EVALUATED — biography not retrieved'))
        if evidence.events_only:
            lines.append('  Musician role: ' + ('PASS' if key in evidence.musician_evidence else 'NOT VERIFIED'))
            continue
        searches = [entry for entry in log if entry['tool'] == 'musicbrainz_search_artists' and normalize(entry.get('arguments', {}).get('query')) == key[0]]
        resolved = evidence.artist_ids.get(key[0])
        if not searches:
            lines.append('  Artist search: NOT CALLED with exact candidate title')
        for entry in searches:
            if not entry['result'].get('ok'):
                lines.append('  Artist search: FAILED — ' + str(entry['result'].get('error_category', 'unknown')))
                continue
            ids = {row.get('mbid') for row in _data(entry).get('artists', []) if normalize(row.get('name')) == key[0] and _valid_mbid(row.get('mbid'))}
            limit = entry['result'].get('effective_arguments', entry.get('arguments', {})).get('limit', MIN_HISTORY_ARTIST_LIMIT)
            lines.append(f'  Artist search: {len(ids)} distinct exact-name MBID(s) returned (limit={limit})')
            if type(limit) is not int or limit < MIN_HISTORY_ARTIST_LIMIT:
                lines.append('    Rejected: search limit below required minimum of 5.')
        if len(evidence.seen_artist_ids.get(key[0], set())) > 1 and not resolved:
            lines.append('  Ambiguity: multiple distinct exact-name MBIDs observed; cannot resolve automatically.')
        elif resolved:
            lines.append('  Scope: resolved within returned results, not a proof of global uniqueness.')
        lines.append(f'  Artist identity: PASS — {resolved}' if resolved else '  Artist identity: FAIL — no unique exact-name MBID retained' if searches else '  Artist identity: NOT EVALUATED — artist search not called')
        credited = []
        if resolved:
            retrievals = [entry for entry in log if entry['tool'] == 'musicbrainz_get_artist_recordings' and entry.get('arguments', {}).get('artist_mbid') == resolved]
            for entry in retrievals:
                lines.append(f"  Catalog retrieval: {len(_data(entry).get('recordings', []))} recordings" if entry['result'].get('ok') else '  Catalog retrieval: FAILED')
            retrieved_ids = {row.get('mbid') for entry in retrievals for row in _data(entry).get('recordings', [])}
            for entry in log:
                if entry['tool'] == 'musicbrainz_lookup_recording':
                    args = entry.get('arguments', {})
                    row = _data(entry)
                    if args.get('mbid') not in retrieved_ids and resolved not in row.get('artist_mbids', []):
                        continue
                    if not entry['result'].get('ok'):
                        reason = 'provider lookup failed'
                    elif not _valid_mbid(row.get('mbid')) or row.get('mbid') != args.get('mbid'):
                        reason = 'invalid or mismatched recording MBID'
                    elif not row.get('title') or not row.get('artist'):
                        reason = 'missing title or artist credit'
                    elif not evidence.recording_association(resolved, row):
                        reason = 'resolved artist MBID absent from recording credits'
                    else:
                        reason = 'accepted lookup and band association' if evidence.recording_association(resolved, row)[0] == 'band' else 'accepted lookup and artist credit'
                    lines.append(f"  Lookup {args.get('mbid')}: {reason}")
            credited = [record for record in evidence.recordings.values() if evidence.recording_association(resolved, record)]
            lines.append(f'  Verified lookups with matching artist or documented band credit: {len(credited)}')
            lookup_attempted = any(
                entry['tool'] == 'musicbrainz_lookup_recording' and (entry.get('arguments', {}).get('mbid') in retrieved_ids or resolved in _data(entry).get('artist_mbids', []))
                or entry['tool'] == 'verify_recordings' and bool(retrieved_ids.intersection(entry.get('arguments', {}).get('recording_mbids', [])))
                for entry in log)
            if not credited:
                lines.append('  Recording association: FAIL — no accepted lookup contains this artist MBID (inspect lookup results, missing fields or credits)' if lookup_attempted else '  Recording association: NOT EVALUATED — no recording verification attempted')
            else:
                lines.append('  Recording association: PASS')
        event = evidence.verified.get(key)
        ids = selected.get((key[0], event['date'], key[2]), []) if event else []
        if ids:
            lines.extend(f'  PAIR ACCEPTED: {mbid}' for mbid in ids)
            if prefs is not None:
                tier, score, genres, supporters = evidence.preference_match(title)
                lines.append(f'  Preference match: {"direct MBID" if tier == 2 else "shared genre" if tier == 1 else "none"}; listen-count score={score}; shared genres={", ".join(genres) or "none"}')
        elif not summaries and not searches:
            lines.append('  PAIR NOT EVALUATED: candidate not investigated')
        elif event and not evidence.genre_verified(key):
            lines.append('  PAIR REJECTED: requested genre not verified')
        elif event and resolved and credited:
            lines.append('  PAIR REJECTED: matching recording already allocated to another event')
        else:
            lines.append('  PAIR REJECTED: required evidence missing')
    lines.append(f'\nMatched pairs: {len(matches)}; verified dates: {len(evidence.verified)}; biographical candidates: {len(evidence.candidates)}')
    for kind in sorted(evidence.kinds):
        lines.append(f'{kind}: {sum(key[2] == kind for key in evidence.verified)} verified date(s)')
    return '\n'.join(lines)
