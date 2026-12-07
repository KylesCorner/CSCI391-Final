"""Conservative, typed evidence for biographical anniversaries and recordings.

No provider calls or regular expressions. Dates and recording associations
are accepted only from the same authoritative observations as before.
"""
from __future__ import annotations
import calendar
from datetime import date
from uuid import UUID
from history_preferences import (requested_personalization, DEFAULT_PLAYLIST_SIZE, DEFAULT_PERSONALIZED_EVENT_COUNT,
    TOOL as PREFERENCE_TOOL, COUNT as PREFERENCE_COUNT, GENRE_TOOL, GENRE_PROFILE_LIMIT)
from history_request import (is_history_recording_request, requested_day, requested_count as _requested_count,
    event_kinds, event_only, is_playlist, tokens, contains_phrase, save_requested)
from history_dates import biography_date as _biography_date, jazz_biography as _jazz_biography, biography_role, role_descriptor

from history_resolution import (resolve_artist, structured_event, wiki_identity, band_links, observed_dates)

DEFAULT_HISTORICAL_TRACKS = DEFAULT_PLAYLIST_SIZE
DEFAULT_BIOGRAPHICAL_EVENTS = 5
MIN_HISTORY_ARTIST_LIMIT = 5


def normalize(text):
    return ' '.join(str(text or '').replace('_', ' ').casefold().split())


def _source_text(data):
    result = data.get('result')
    if isinstance(result, str):
        return [result]
    if not isinstance(result, dict):
        return []
    texts = [result['summary']] if isinstance(result.get('summary'), str) else []
    facts = result.get('facts')
    if isinstance(facts, list):
        texts.extend(f for f in facts if isinstance(f, str))
    return texts


def _valid_mbid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def execute_history_artist_search(execute, arguments):
    effective = dict(arguments)
    effective['limit'] = max(MIN_HISTORY_ARTIST_LIMIT, effective.get('limit', MIN_HISTORY_ARTIST_LIMIT))
    result = execute('musicbrainz_search_artists', effective)
    return {**result, 'effective_arguments': effective}


def requested_genre(prompt):
    words = set(tokens(prompt))
    found = words & {'jazz', 'blues', 'rock', 'classical', 'pop', 'genre'}
    if contains_phrase(prompt, 'hip hop'):
        found.add('hip hop')
    if not found:
        return None
    return 'jazz' if found == {'jazz'} else 'unsupported'


class HistoryEvidence:
    def __init__(self, month, day, genre=None, *, preferences=None):
        self.month, self.day = month, day
        self.candidates = {}
        self.verified = {}
        self.recordings = {}
        self.artist_ids = {}
        self.seen_artist_ids = {}
        self.genre = genre
        self.genre_evidence = set()
        self.musician_evidence = set()
        self.hints = {}
        self.biographies = {}
        self.feed_extracts = {}
        self.feed_descriptions = {}
        self.artist_rows = {}
        self.band_candidates = {}  # (person MBID, recording MBID) -> credited band + source
        self.identity_status = {}
        self.preferences = preferences
        self.kinds = {'births', 'deaths'}
        self.playlist = False
        self.events_only = False
        self.target = None

    def configure(self, prompt):
        self.kinds = event_kinds(prompt)
        self.playlist = is_playlist(prompt)
        self.events_only = event_only(prompt)
        self.target = _requested_count(prompt) or (
            DEFAULT_HISTORICAL_TRACKS if self.playlist else
            DEFAULT_BIOGRAPHICAL_EVENTS if self.events_only else
            DEFAULT_PERSONALIZED_EVENT_COUNT if self.preferences is not None else 1)
        return self.target

    def genre_hint(self, title):
        return self.genre == 'jazz' and 'jazz' in tokens(self.hints.get(normalize(title), ''))

    def genre_verified(self, key):
        return self.genre is None or key in self.genre_evidence

    def observe(self, name, arguments, result):
        if self.preferences is not None and name in {PREFERENCE_TOOL, GENRE_TOOL}:
            if name == PREFERENCE_TOOL:
                self.preferences.observe(arguments, result)
            else:
                self.preferences.observe_genres(arguments, result)
            return result
        if not result.get('ok') or not isinstance(result.get('data'), dict):
            return result
        data = result['data']
        if name == 'wikipedia_music_on_this_day':
            if (data.get('month'), data.get('day')) != (self.month, self.day):
                return {'ok': False, 'tool': name, 'error': 'Date does not match the user request.', 'error_category': 'input'}
            for event in [*data.get('matches', []), *data.get('reserve_candidates', [])]:
                if not isinstance(event, dict):
                    continue
                article = event.get('article') or {}
                if not isinstance(article, dict):
                    continue
                title, year, kind = article.get('title'), event.get('year'), event.get('type')
                if isinstance(title, str) and title.strip() and type(year) is int and 1 <= year <= 9999 and kind in self.kinds:
                    try:
                        date(year, self.month, self.day)
                    except ValueError:
                        continue
                    self.candidates[(normalize(title), year, kind)] = title
                    self.hints[normalize(title)] = str(event.get('event', '')) + ' ' + str(article.get('summary', ''))
                    if wiki_identity(article.get('url'), title) and isinstance(article.get('summary'), str):
                        self.feed_extracts[normalize(title)] = article['summary']
                    if wiki_identity(article.get('url'), title) and isinstance(article.get('description'), str):
                        self.feed_descriptions[normalize(title)] = article['description']
        elif name in {'wikipedia_summary', 'wikipedia_facts'}:
            title = data.get('title')
            inner = data.get('result')
            if isinstance(inner, dict) and inner.get('title') and normalize(inner['title']) != normalize(title):
                return result
            verified = []
            url = data.get('source_url')
            if not wiki_identity(url, title) or normalize(arguments.get('title')) != normalize(title):
                return result
            texts = _source_text(data)
            extract = self.feed_extracts.get(normalize(title))
            if extract and extract not in texts:
                texts.append(extract)
            self.biographies[normalize(title)] = (url, texts)
            for key, candidate_title in self.candidates.items():
                person, year, kind = key
                if person != normalize(title):
                    continue
                births, deaths = observed_dates(texts, [candidate_title])
                wanted = date(year, self.month, self.day)
                observed = births if kind == 'births' else deaths
                if observed == {wanted} and any(_biography_date(t, candidate_title, year, self.month, self.day, kind) for t in texts):
                    row = {'artist': candidate_title, 'date': date(year, self.month, self.day).isoformat(), 'kind': kind, 'source_url': url}
                    self.verified[key] = row
                    verified.append(row)
                    if any(biography_role(t, candidate_title, year, self.month, self.day, kind) for t in texts):
                        self.musician_evidence.add(key)
                    if self.genre == 'jazz' and any(_jazz_biography(t, candidate_title, year, self.month, self.day, kind) for t in texts):
                        self.genre_evidence.add(key)
            result = {**result, 'data': {**data, 'verified_biographical_events': verified,
                'verified_genre_events': [row for key, row in self.verified.items() if key in self.genre_evidence]}}
        elif name == 'musicbrainz_search_artists':
            effective = result.get('effective_arguments', arguments)
            query = normalize(effective.get('query'))
            limit = effective.get('limit', MIN_HISTORY_ARTIST_LIMIT)
            events = [(key, title) for key, title in self.candidates.items() if key[0] == query]
            url, texts = self.biographies.get(query, (None, []))
            row, status, ids = resolve_artist(data.get('artists', []), effective.get('query', ''),
                [(key[2], date(key[1], self.month, self.day)) for key, _ in events], texts,
                already_verified=any(key in self.verified for key, _ in events), limit=limit)
            seen = self.seen_artist_ids.setdefault(query, set())
            seen.update(ids)
            self.artist_ids.pop(query, None)
            self.artist_rows.pop(query, None)
            if status == 'unique_within_returned_results' and len(seen) > 1:
                row, status = None, 'ambiguous'
            if row is not None and (url or status == 'unique_within_returned_results'):
                mid = row['mbid'].lower()
                self.artist_ids[query] = mid
                self.artist_rows[query] = row
                if status == 'structured_lifespan_match':
                    for key, title in events:
                        wanted = date(key[1], self.month, self.day)
                        ok, role, jazz = structured_event(row, title, wanted, key[2], texts, self.feed_descriptions.get(query))
                        if ok:
                            self.verified[key] = {**self.verified.get(key, {}), 'artist': title,
                                'date': wanted.isoformat(), 'kind': key[2], 'source_url': url,
                                'date_source': f'https://musicbrainz.org/artist/{mid}'}
                            if role:
                                self.musician_evidence.add(key)
                            if self.genre == 'jazz' and jazz:
                                self.genre_evidence.add(key)
            self.identity_status[query] = status
            result = {**result, 'data': {**data, 'history_artist_identity': {
                'status': status, 'effective_limit': limit,
                'distinct_exact_name_mbids': sorted(seen), 'resolved_mbid': self.artist_ids.get(query)}}}
        elif name == 'musicbrainz_get_artist_recordings' and arguments.get('associated_bands') is True and self.playlist:
            parent = arguments.get('artist_mbid')
            if parent in self.artist_ids.values() and data.get('artist_mbid') == parent:
                links = band_links(data.get('band_membership'), parent)
                queried = set(data.get('queried_band_mbids', []))
                for row in data.get('recordings', []):
                    if not isinstance(row, dict) or not _valid_mbid(row.get('mbid')):
                        continue
                    for band in row.get('artist_mbids', []):
                        if band in links and band in queried:
                            self.band_candidates[(parent, row['mbid'])] = (band, links[band])
                            break
        elif name in {'musicbrainz_lookup_recording', 'verify_recordings'}:
            rows = [data] if name == 'musicbrainz_lookup_recording' else data.get('recordings', [])
            for row in rows:
                if not isinstance(row, dict):
                    continue
                mbid = row.get('mbid')
                if _valid_mbid(mbid) and row.get('title') and row.get('artist'):
                    if name == 'musicbrainz_lookup_recording' and mbid != arguments.get('mbid'):
                        continue
                    expected_artist = result.get('history_expected_artist')
                    if expected_artist is not None and not self.recording_association(expected_artist, row):
                        continue
                    if name == 'verify_recordings' and mbid not in arguments.get('recording_mbids', []):
                        continue
                    self.recordings[mbid] = row
        return result

    def has_musician_description(self, title):
        description = self.feed_descriptions.get(normalize(title))
        return bool(description and role_descriptor('was ' + description))

    def can_resolve_structured(self, title):
        key = normalize(title)
        if key not in self.biographies:
            return False
        _, texts = self.biographies[key]
        # A complete, subject-bound conflicting date is a veto, not a missing
        # date. Do not waste a search on a branch the resolver must reject.
        births, deaths = observed_dates(texts, [title])
        relevant = [(kind, date(year, self.month, self.day))
                    for person, year, kind in self.candidates if person == key and kind in self.kinds]
        if not relevant or any((births if kind == 'births' else deaths) - {wanted}
                               for kind, wanted in relevant):
            return False
        # A source-bound feed article or recognizable biography subject is
        # required; arbitrary/mismatched MCP prose is not an investigation lead.
        return key in self.feed_extracts or key in self.feed_descriptions or any(
            normalize(text).startswith(key + ' ') for text in texts)

    def recording_association(self, person, record):
        if not _valid_mbid(person):
            return None
        if person in record.get('artist_mbids', []):
            return ('direct', None)
        link = self.band_candidates.get((person, record.get('mbid'))) if self.playlist else None
        if link and link[0] in record.get('artist_mbids', []):
            return ('band', link)
        return None

    def preference_match(self, artist):
        return self.preferences.match(self.artist_ids.get(normalize(artist))) if self.preferences is not None else (0, 0, (), 0)

    def preference_score(self, artist):
        return self.preference_match(artist)[1]

    def event_rows(self):
        """Verified musical biographies, independent of catalog retrieval."""
        return [row for key, row in self.verified.items() if key[2] in self.kinds
                and self.genre_verified(key) and (key in self.musician_evidence or
                    self.genre == 'jazz' and key in self.genre_evidence)]

    def _balanced_selection(self, rows, kind_of):
        """Preserve both represented anniversary types when the target permits."""
        count = self.target or len(rows)
        selected = list(rows[:count])
        if count >= 2 and self.kinds == {'births', 'deaths'} and len(selected) >= 2:
            present = {kind_of(row) for row in selected}
            for kind in self.kinds - present:
                other = next((row for row in rows[count:] if kind_of(row) == kind), None)
                if other is not None:
                    selected[-1] = other
        return selected

    def selected_rows(self):
        return self._balanced_selection(self.matched(), lambda pair: pair[0]['kind'])

    def selected_events(self):
        return self._balanced_selection(self.event_rows(), lambda event: event['kind'])

    def _ranked_events(self):
        events = [(key, event) for key, event in self.verified.items()
                  if key[2] in self.kinds and self.genre_verified(key)]
        if self.preferences is not None:
            events.sort(key=lambda item: self.preference_match(item[1]['artist'])[:2], reverse=True)
        # Within a preference tier, preserve feed/observation order.
        return events

    def matched(self):
        """Verified recording IDs only. Allocate round-robin by artist.

        Legacy event/recording requests retain one distinct match per event.
        Playlist requests can reuse an artist, but never a recording MBID.
        """
        groups = []
        for key, event in self._ranked_events():
            resolved = self.artist_ids.get(key[0])
            if not resolved:
                continue
            records = [record for record in self.recordings.values() if self.recording_association(resolved, record)]
            if records:
                groups.append((key, event, records))
        rows, seen = [], set()
        # Prefer verified taste matches, then diversify among artists in that tier.
        tiers = sorted({self.preference_match(event['artist'])[0] for _, event, _ in groups}, reverse=True)
        for tier in tiers:
            pool = [(key, event, list(records)) for key, event, records in groups
                    if self.preference_match(event['artist'])[0] == tier]
            while pool:
                remaining = []
                for key, event, records in pool:
                    while records and records[0]['mbid'] in seen:
                        records.pop(0)
                    if records:
                        record = records.pop(0)
                        rows.append((event, record))
                        seen.add(record['mbid'])
                        if self.playlist and records:
                            remaining.append((key, event, records))
                pool = remaining
        return rows


def render_history(result, evidence, prompt):
    """Render checked records/events only; retain executor-owned failure statuses."""
    from execution import RunStatus
    evidence.configure(prompt)
    incomplete = result.status not in {RunStatus.ANSWERED, RunStatus.LOW_CONFIDENCE}
    failure_text = result.answer if incomplete else None
    if result.status == RunStatus.POLICY_HALT:
        result.sources = []
        return result
    personalized = requested_personalization(prompt)
    count = evidence.target
    rows = evidence.selected_rows()
    events = evidence.selected_events() if evidence.events_only else []
    date_label = f'{calendar.month_name[evidence.month]} {evidence.day}'
    lines = [f'On This Day — {date_label}', '']
    sources = []
    if evidence.events_only:
        if not events:
            lines.append('No date-verified musical biography was established in this run. This does not establish that no historical events exist.')
        for i, event in enumerate(events, 1):
            verb = 'was born' if event['kind'] == 'births' else 'died'
            lines.extend([f"{i}. {event['artist']} {verb} on {event['date']}.", f"   Wikipedia: {event['source_url']}", ''])
            sources.append(event['source_url'])
            if event.get('date_source'):
                lines.insert(len(lines)-1, '   Structured lifespan: ' + event['date_source'])
                sources.append(event['date_source'])
    else:
        if not rows:
            lines.append('No defensible date-verified musician/recording pair was found in this run. This does not establish that no historical events exist.')
        for i, (event, recording) in enumerate(rows, 1):
            verb = 'was born' if event['kind'] == 'births' else 'died'
            mbid = recording['mbid']
            mb_url = f'https://musicbrainz.org/recording/{mbid}'
            lines.extend([f"{i}. {event['artist']} {verb} on {event['date']}.",
                          f"   Wikipedia: {event['source_url']}",
                          f"   Related recording: {recording['title']} — {recording['artist']}",
                          f'   MusicBrainz: {mb_url}', f'   Recording MBID: {mbid}', ''])
            if event.get('date_source'):
                lines.insert(len(lines)-1, '   Structured lifespan: ' + event['date_source'])
                sources.append(event['date_source'])
            person = evidence.artist_ids.get(normalize(event['artist']))
            association = evidence.recording_association(person, recording)
            if association and association[0] == 'band':
                link_url = f'https://musicbrainz.org/artist/{person}/relationships'
                lines.insert(len(lines)-1, f'   Band association: {association[1][1]} (documented membership; individual performance not verified). {link_url}')
                sources.append(link_url)
            if evidence.genre == 'jazz':
                lines.insert(len(lines)-1, '   Genre evidence: jazz association supported by source-bound biographical evidence.')
            if personalized:
                tier, score, genres, supporters = evidence.preference_match(event['artist'])
                if tier == 2:
                    reason = f'{score} {evidence.preferences.range_label()} listens in ListenBrainz top artists (direct artist MBID match).'
                elif tier == 1:
                    reason = f'MusicBrainz genre overlap ({", ".join(genres)}) with {supporters} sampled top artist(s), totaling {score} recorded listens; indirect taste match.'
                else:
                    reason = 'No established ListenBrainz taste match; unpersonalized fallback.'
                lines.insert(len(lines)-1, '   Preference evidence: ' + reason)
                if tier:
                    artist_id = evidence.artist_ids.get(normalize(event['artist']))
                    artist_url = f'https://musicbrainz.org/artist/{artist_id}'
                    lines.insert(len(lines)-1, f'   Artist identity / catalog: {artist_url}')
                    sources.append(artist_url)
            sources.extend([event['source_url'], mb_url])
        if rows:
            lines.append('Related recordings are catalog matches, not claims about their release dates.')
    total = len(events) if evidence.events_only else len(rows)
    if total < count:
        unit = 'biographical events' if evidence.events_only else 'recordings' if evidence.playlist else 'event/recording pairs'
        lines.append(f'Only {total} of {count} requested {unit} could be verified.')
    represented = {event['kind'] for event in events} if evidence.events_only else {event['kind'] for event, _ in rows}
    absent = sorted(evidence.kinds - represented)
    if absent:
        lines.append('No verified ' + ' or '.join(absent) + ' are represented in this selection; the bounded search is not exhaustive.')
    limitations = ['This feature covers musician births and deaths only; release anniversaries and other historical events are not verified.']
    if evidence.genre == 'unsupported':
        limitations.append('Only jazz-specific genre verification is supported; other or multiple genres cannot be certified.')
    elif evidence.genre == 'jazz':
        lines.append('Jazz relevance is checked using conservative source-bound biographical evidence, not comprehensive genre classification.')
    if personalized and not evidence.events_only:
        prefs = evidence.preferences
        hits = sum(evidence.preference_score(event['artist']) > 0 for event, _ in rows)
        if prefs is None or prefs.status != 'available' or not hits:
            limitations.append('Personalization unavailable: ' + (prefs.limitation() if prefs is not None else 'No preference evidence was collected.') + ' Any returned recordings are unpersonalized.')
        else:
            direct = sum(evidence.preference_match(event['artist'])[0] == 2 for event, _ in rows)
            lines.append(f'Personalization: {hits}/{len(rows)} verified pairs have preference evidence ({direct} direct artist matches, {hits-direct} indirect genre matches). Direct matches rank before genre overlap; listen counts break ties.')
            if hits < len(rows):
                limitations.append('Partial personalization: remaining tracks have no established preference evidence.')
        if prefs is not None and prefs.time_range is not None:
            lines.append(f'Taste evidence: top {PREFERENCE_COUNT} {prefs.range_label()} ListenBrainz artists (range={prefs.time_range}); exact MusicBrainz genre labels from up to {GENRE_PROFILE_LIMIT} of those artists. Rankings cover investigated candidates only; genre overlap is a proxy, not proof of individual preference.')
        else:
            lines.append('Taste evidence: no usable ListenBrainz preference profile was obtained.')
        if prefs is not None and prefs.attempts:
            lines.append('Statistics ranges attempted: ' + ', '.join(f"{a['time_range']} ({a['status']})" for a in prefs.attempts) + '.')
    if evidence.playlist:
        lines.append('Historical research produced a draft; playlist creation requires separate approval.' if save_requested(prompt) else 'No playlist was saved or exported.')
    if failure_text:
        lines.extend(['', 'Execution incomplete: ' + failure_text])
    lines.extend(['', *limitations])
    result.answer = '\n'.join(lines).strip()
    result.sources = list(dict.fromkeys(sources))
    if incomplete:
        result.confidence = 'low'
    elif not total or total < count or len(limitations) > 1:
        result.status = RunStatus.LOW_CONFIDENCE
        result.confidence = 'low'
    elif result.confidence == 'high':
        result.confidence = 'medium'
    return result
