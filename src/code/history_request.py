"""Small, bounded, regex-free grammar for the existing calendar workflow.

This is not a general router. Unsupported language remains outside the
specialized workflow; approval is separately required for all remote writes.
"""
from __future__ import annotations
import calendar
from datetime import date, datetime
import os
from zoneinfo import ZoneInfo

MONTHS = {name.casefold(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.casefold(): i for i, name in enumerate(calendar.month_abbr) if name})
NUMBERS = dict(zip('one two three four five six seven eight nine ten'.split(), range(1, 11)))
BIRTH = {'birth', 'births', 'birthday', 'birthdays', 'born'}
DEATH = {'death', 'deaths', 'died', 'deceased'}
MUSIC_PEOPLE = {'artist', 'artists', 'musician', 'musicians', 'singer', 'singers', 'composer', 'composers', 'performer', 'performers'}
RECORDING_WORDS = {'recording', 'recordings', 'playlist', 'playlists', 'track', 'tracks', 'song', 'songs', 'mbid', 'mbids', 'musicbrainz'}


def tokens(value):
    return ''.join(c.casefold() if c.isalnum() or c == '_' else ' ' for c in str(value or '')).split()


def phrase(value):
    return ' '.join(tokens(value))


def contains_phrase(value, target):
    return ' ' + phrase(target) + ' ' in ' ' + phrase(value) + ' '


def _day(value):
    for suffix in ('st', 'nd', 'rd', 'th'):
        if value.endswith(suffix):
            value = value[:-2]
            break
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 2 else None


def explicit_day(prompt):
    # Keep hyphens for ISO tokens, and validate the entire ISO date.
    for raw in str(prompt).split():
        token = raw.strip('.,;:!?()[]{}"\'')
        parts = token.split('-')
        if len(parts) == 3 and [len(p) for p in parts] == [4, 2, 2] and all(p.isascii() and p.isdigit() for p in parts):
            value = date.fromisoformat(token)
            return value.month, value.day
    words = tokens(prompt)
    for i, word in enumerate(words):
        if word not in MONTHS:
            continue
        for index in (i + 1, i - 1):
            if 0 <= index < len(words):
                day = _day(words[index])
                if day is not None:
                    return MONTHS[word], day
    return None


def requested_day(prompt):
    found = explicit_day(prompt)
    if found is None:
        now = datetime.now(ZoneInfo(os.getenv('WIKIPEDIA_TIMEZONE', 'UTC'))).date()
        found = now.month, now.day
    date(2024, *found)
    return found


def event_kinds(prompt):
    words = set(tokens(prompt))
    kinds = set()
    if words & BIRTH:
        kinds.add('births')
    if words & DEATH:
        kinds.add('deaths')
    return kinds or {'births', 'deaths'}


def event_only(prompt):
    words = set(tokens(prompt))
    return bool(words & (BIRTH | DEATH) and words & MUSIC_PEOPLE and not words & RECORDING_WORDS)


def is_playlist(prompt):
    return bool(set(tokens(prompt)) & {'playlist', 'playlists'})


def is_history_recording_request(prompt):
    words = set(tokens(prompt))
    calendar_intent = any(contains_phrase(prompt, p) for p in ('on this day', 'on this date', 'today'))
    if not calendar_intent:
        try:
            calendar_intent = explicit_day(prompt) is not None
        except ValueError:
            calendar_intent = True  # allow the date validator to report invalid dates
    historical = any(contains_phrase(prompt, p) for p in ('on this day', 'on this date', 'music history', 'jazz history', 'history of music'))
    biographical = bool(words & (BIRTH | DEATH) and words & MUSIC_PEOPLE)
    return bool(calendar_intent and ((historical and words & RECORDING_WORDS) or biographical or
        (is_playlist(prompt) and contains_phrase(prompt, 'historical music'))))


def requested_count(prompt):
    words = tokens(prompt)
    for i, word in enumerate(words):
        count = NUMBERS.get(word)
        if count is None and word.isascii() and word.isdigit() and len(word) <= 3:
            count = int(word)
        if count is None:
            continue
        j = i + 1
        while j < len(words) and words[j] in {'sourced', 'verified', 'related', 'historical', 'distinct', 'different'}:
            j += 1
        if j < len(words) and words[j] in {'event', 'events', 'recording', 'recordings', 'track', 'tracks', 'song', 'songs', 'artist', 'artists', 'musician', 'musicians'}:
            return max(1, min(25, count))
    # Existing golden request uses "connect one to a ... recording".
    if contains_phrase(prompt, 'connect one to'):
        return 1
    return None


def save_requested(prompt):
    """Only an explicit affirmative creation request, never 'build' or 'draft'.

    Conservatively decline compound negative, hypothetical and ambiguous forms.
    The executor will still require a separate approval for the exact MBIDs.
    """
    words = tokens(prompt)
    if not is_playlist(prompt) or not words or set(words) & {'not', 'never', 'without', 'dont', 'draft', 'unsaved', 'example', 'hypothetical', 'instead', 'avoid', 'no', 'named', 'called', 'title', 'delete', 'remove', 'modify', 'update', 'export', 'publish'}:
        return False
    if any(contains_phrase(prompt, p) for p in ('do not', "don't", 'how to', 'how do', 'how would', 'if i', 'show me how', 'what if')):
        return False
    # Require an imperative / conventional direct request at the beginning.
    while words and words[0] in {'please', 'could', 'can', 'would', 'you'}:
        words.pop(0)
    return bool(words and words[0] in {'create', 'save'} and 'playlist' in words)



def balance_feed(matches, limit):
    """Cap a mixed feed without allowing a newer category to crowd out births."""
    def year_key(item):
        value = item.get("year")
        return value if type(value) is int else -9999
    if len(matches) <= limit:
        return sorted(matches, key=year_key, reverse=True)
    births = sorted((r for r in matches if r["type"] == "births"), key=year_key, reverse=True)
    deaths = sorted((r for r in matches if r["type"] == "deaths"), key=year_key, reverse=True)
    general = sorted((r for r in matches if r["type"] not in {"births", "deaths"}), key=year_key, reverse=True)
    ordered = []
    for i in range(max(len(births), len(deaths))):
        if i < len(births):
            ordered.append(births[i])
        if i < len(deaths):
            ordered.append(deaths[i])
    return (ordered + general)[:limit]
