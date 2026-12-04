"""Conservative evidence checks for the On This Day vertical slice.

No provider calls here. The agent still selects and executes its own tools.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime
import os
import re
from uuid import UUID
from zoneinfo import ZoneInfo

_MONTHS = {name.casefold(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.casefold(): i for i, name in enumerate(calendar.month_abbr) if name})
_MONTH_PATTERN = '|'.join(sorted(_MONTHS, key=len, reverse=True))
_MD = re.compile(rf'\b(?P<month>{_MONTH_PATTERN})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b', re.I)
_DM = re.compile(rf'\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month>{_MONTH_PATTERN})\b', re.I)
_ISO = re.compile(r'\b\d{4}-(\d{2})-(\d{2})\b')


def is_history_recording_request(prompt: str) -> bool:
    text = prompt.casefold()
    historical = re.search(r'\bon this day\b|\bmusic history\b|\bjazz history\b|\bmusic-history\b|\bhistory of music\b', text)
    catalog = re.search(r'\b(?:recordings?|playlists?|tracks?|songs?|mbids?|musicbrainz)\b', text)
    date_intent = bool(re.search(r'\bon this day\b|\btoday\b|\bon this date\b', text) or _MD.search(prompt) or _DM.search(prompt) or _ISO.search(prompt))
    return bool(historical and catalog and date_intent)


def requested_day(prompt: str) -> tuple[int, int]:
    """Named months or ISO dates; otherwise the configured calendar day."""
    iso = _ISO.search(prompt)
    if iso:
        month, day = map(int, iso.groups())
    elif (m := _MD.search(prompt) or _DM.search(prompt)):
        month, day = _MONTHS[m['month'].casefold()], int(m['day'])
    else:
        now = datetime.now(ZoneInfo(os.getenv('WIKIPEDIA_TIMEZONE', 'UTC'))).date()
        month, day = now.month, now.day
    date(2024, month, day)
    return month, day


def normalize(text):
    return ' '.join(str(text or '').replace('_', ' ').casefold().split())


def _date_pattern(year, month, day):
    names = [calendar.month_name[month], calendar.month_abbr[month]]
    name = '(?:' + '|'.join(re.escape(n) for n in names) + ')'
    return re.compile(rf'(?<!\w)(?:{name}\.?\s+0?{day}(?:st|nd|rd|th)?[,]?\s+{year}|0?{day}(?:st|nd|rd|th)?\s+{name}\.?[,]?\s+{year}|{year}-{month:02d}-{day:02d})(?!\w)', re.I)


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


def _biography_date(text, artist, year, month, day, kind):
    """Accept explicit birth/death or a conventional lifespan parenthesis.

    A date anywhere in a biography is NOT sufficient to verify the event.
    This is intentionally conservative; unusual formats remain unverified.
    """
    pattern = _date_pattern(year, month, day).pattern
    subject = r'(?<!\w)' + r'\s+'.join(re.escape(part) for part in artist.replace('_', ' ').split()) + r'(?!\w)'
    if kind == 'births':
        explicit = rf'{subject}\s+(?:was\s+)?born\s+(?:on\s+)?{pattern}'
        lifespan = rf'{subject}\s*\(\s*{pattern}\s*[–—-]'
    elif kind == 'deaths':
        explicit = rf'{subject}\s+died\s+(?:on\s+)?{pattern}'
        lifespan = rf'{subject}\s*\([^()\n]{{1,80}}[–—-]\s*{pattern}\s*\)'
    else:
        return False
    if re.search(explicit, text, re.I) or re.search(lifespan, text, re.I):
        return True
    return _middle_name_lifespan(text, artist, pattern, kind)


def _middle_name_lifespan(text, artist, pattern, kind):
    """Recognize an expanded two-part article name in the biography lead.

    Only accept one to three middle names/initials between the exact first
    and last names, immediately followed by a complete lifespan. The caller
    already checks the article identity and source URL. Do not use this as
    general alias resolution or as a search for dates elsewhere in the prose.
    """
    parts = artist.replace('_', ' ').split()
    if len(parts) != 2:
        return False
    # Name components, not arbitrary intervening prose. Require conventional
    # capitalization for added tokens; reject sentence/paragraph boundaries.
    token = r"[^\W\d_]+(?:[-’'][^\W\d_]+)*\.?"
    month_name = rf'(?:{_MONTH_PATTERN})'
    other_date = (rf'(?:{month_name}\.?[ \t]+\d{{1,2}},?[ \t]+\d{{4}}'
                  rf'|\d{{1,2}}[ \t]+{month_name}\.?[,]?[ \t]+\d{{4}}'
                  rf'|\d{{4}}-\d{{2}}-\d{{2}})')
    birth, death = (pattern, other_date) if kind == 'births' else (other_date, pattern)
    lead = re.compile(
        rf'\A[ \t]*{re.escape(parts[0])}[ \t]+'
        rf'(?P<middle>{token}(?:[ \t]+{token}){{0,2}})[ \t]+'
        rf'{re.escape(parts[1])}[ \t]*\([ \t]*'
        rf'{birth}[ \t]*[–—-][ \t]*{death}[ \t]*\)'
        rf'[ \t]+(?:was|is)\b', re.I)
    match = lead.match(text)
    return bool(match and all(word[0].isupper() for word in match['middle'].split()))


def _valid_mbid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except (ValueError, AttributeError, TypeError):
        return False


MIN_HISTORY_ARTIST_LIMIT = 5


def execute_history_artist_search(execute, arguments):
    """Apply a bounded search floor after registry argument validation.

    Preserve model arguments for tracing; record the actual request separately
    so replay and diagnostics use the provider's effective limit.
    """
    effective = dict(arguments)
    effective['limit'] = max(MIN_HISTORY_ARTIST_LIMIT, effective.get('limit', MIN_HISTORY_ARTIST_LIMIT))
    result = execute('musicbrainz_search_artists', effective)
    return {**result, 'effective_arguments': effective}


class HistoryEvidence:
    def __init__(self, month, day):
        self.month, self.day = month, day
        self.candidates = {}
        self.verified = {}
        self.recordings = {}
        self.artist_ids = {}
        self.seen_artist_ids = {}

    def observe(self, name, arguments, result):
        if not result.get('ok') or not isinstance(result.get('data'), dict):
            return result
        data = result['data']
        if name == 'wikipedia_music_on_this_day':
            if (data.get('month'), data.get('day')) != (self.month, self.day):
                return {'ok': False, 'tool': name, 'error': 'Date does not match the user request.', 'error_category': 'input'}
            for event in data.get('matches', []):
                article = event.get('article') or {}
                title, year, kind = article.get('title'), event.get('year'), event.get('type')
                if isinstance(title, str) and title.strip() and type(year) is int and 1 <= year <= 9999 and kind in {'births', 'deaths'}:
                    try:
                        date(year, self.month, self.day)
                    except ValueError:
                        continue
                    self.candidates[(normalize(title), year, kind)] = title
        elif name in {'wikipedia_summary', 'wikipedia_facts'}:
            title = data.get('title')
            inner = data.get('result')
            if isinstance(inner, dict) and inner.get('title') and normalize(inner['title']) != normalize(title):
                return result  # Ambiguous redirect: do not certify identity.
            verified = []
            url = data.get('source_url')
            if not isinstance(url, str) or not url.startswith('https://en.wikipedia.org/wiki/'):
                return result
            for key, candidate_title in self.candidates.items():
                person, year, kind = key
                if person == normalize(title) and any(_biography_date(t, candidate_title, year, self.month, self.day, kind) for t in _source_text(data)):
                    row = {'artist': candidate_title, 'date': date(year, self.month, self.day).isoformat(), 'kind': kind, 'source_url': url}
                    self.verified[key] = row
                    verified.append(row)
            result = {**result, 'data': {**data, 'verified_biographical_events': verified}}
        elif name == 'musicbrainz_search_artists':
            effective = result.get('effective_arguments', arguments)
            query = normalize(effective.get('query'))
            limit = effective.get('limit', MIN_HISTORY_ARTIST_LIMIT)
            ids = {a['mbid'].lower() for a in data.get('artists', [])
                   if normalize(a.get('name')) == query and _valid_mbid(a.get('mbid'))}
            seen = self.seen_artist_ids.setdefault(query, set())
            seen.update(ids)
            self.artist_ids.pop(query, None)
            if len(seen) > 1:
                status = 'ambiguous'
            elif type(limit) is not int or limit < MIN_HISTORY_ARTIST_LIMIT:
                status = 'insufficient_search_limit'
            elif len(ids) != 1:
                status = 'no_unique_exact_name'
            else:
                status = 'unique_within_returned_results'
                self.artist_ids[query] = next(iter(ids))
            result = {**result, 'data': {**data, 'history_artist_identity': {
                'status': status, 'effective_limit': limit,
                'distinct_exact_name_mbids': sorted(seen),
                'resolved_mbid': self.artist_ids.get(query),
            }}}
        elif name in {'musicbrainz_lookup_recording', 'verify_recordings'}:
            rows = [data] if name == 'musicbrainz_lookup_recording' else data.get('recordings', [])
            for row in rows:
                mbid = row.get('mbid')
                if _valid_mbid(mbid) and row.get('title') and row.get('artist'):
                    if name == 'musicbrainz_lookup_recording' and mbid != arguments.get('mbid'):
                        continue
                    if name == 'verify_recordings' and mbid not in arguments.get('recording_mbids', []):
                        continue
                    self.recordings[mbid] = row
        return result

    def matched(self):
        """One verified recording per date-verified artist; deduplicate MBIDs."""
        rows, seen = [], set()
        for key, event in self.verified.items():
            artist = key[0]
            resolved = self.artist_ids.get(artist)
            if not resolved:
                continue
            for mbid, record in self.recordings.items():
                if mbid not in seen and resolved in record.get('artist_mbids', []):
                    rows.append((event, record))
                    seen.add(mbid)
                    break
        return rows


def _requested_count(prompt):
    words = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5}
    match = re.search(r'\b(\d{1,2}|one|two|three|four|five)\s+(?:sourced\s+|verified\s+|related\s+|historical\s+)*(?:events?|recordings?|tracks?|songs?)\b', prompt, re.I)
    if not match:
        return None
    token = match[1].casefold()
    return max(1, min(10, words[token] if token in words else int(token)))


def render_history(result, evidence, prompt):
    """Render checked records only. Retain executor-owned failure statuses."""
    from execution import RunStatus

    if result.status not in {RunStatus.ANSWERED, RunStatus.LOW_CONFIDENCE}:
        # An incomplete run must not be reported as successful. Remove any
        # model-supplied sources that have not passed this feature's checks.
        result.sources = []
        return result
    count = _requested_count(prompt)
    rows = evidence.matched()
    if count is not None:
        rows = rows[:count]
    date_label = f'{calendar.month_name[evidence.month]} {evidence.day}'
    lines = [f'On This Day — {date_label}', '']
    sources = []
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
        sources.extend([event['source_url'], mb_url])
    if rows:
        lines.append('Related recordings are catalog matches, not claims about their release dates.')
    if count is not None and len(rows) < count:
        lines.append(f'Only {len(rows)} of {count} requested event/recording pairs could be verified.')
    limitations = ['This initial feature covers musician births and deaths only; release anniversaries and other historical events are not verified.']
    if re.search(r'\b(?:jazz|blues|rock|classical|pop|hip.hop|genre)\b', prompt, re.I):
        limitations.append('Genre-specific filtering is not independently verified in this version.')
    if re.search(r'\blistenbrainz\b|\bmy (?:tastes|preferences|listening history)\b', prompt, re.I):
        limitations.append('ListenBrainz personalization is not implemented in this version.')
    if re.search(r'\b(?:save|export|publish)\b', prompt, re.I):
        limitations.append('No playlist was saved or exported.')
    lines.extend(['', *limitations])
    result.answer = '\n'.join(lines).strip()
    result.sources = list(dict.fromkeys(sources))
    if not rows or (count is not None and len(rows) < count) or len(limitations) > 1:
        result.status = RunStatus.LOW_CONFIDENCE
        result.confidence = 'low'
    elif result.confidence == 'high':
        result.confidence = 'medium'  # Text-pattern checks are not independent historical proof.
    return result
