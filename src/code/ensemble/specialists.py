"""Concrete local-first specialists for the read-only On This Day pipeline.

Models select actions, never certify evidence. Provider dispatch belongs to Pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import json
from pathlib import Path
from time import monotonic
from uuid import UUID

from .messages import (Action, CurationMessage, HistoricalEvent, MatchingMessage,
                       RecordingMatch, ResearchMessage, BiographyCandidate, TasteEvidence)

PROMPTS = Path(__file__).resolve().parents[3] / 'prompts' / 'ensemble'
RESEARCH_TOOLS = frozenset({'wikipedia_music_on_this_day', 'wikipedia_summary'})
MATCHING_TOOLS = frozenset({'musicbrainz_search_artists', 'musicbrainz_get_artist_recordings',
                            'musicbrainz_lookup_recording'})


def _key(name, args):
    return name, json.dumps(args, sort_keys=True, ensure_ascii=False)


def _id(value):
    try:
        return str(UUID(value)) if isinstance(value, str) and str(UUID(value)) == value.lower() else None
    except (ValueError, AttributeError):
        return None


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 512


class _Selector:
    """One model call per nonterminal decision; bounded deterministic recovery."""
    def __init__(self, model, schemas, trace, stage, allowed):
        self.model, self.trace, self.stage = model, trace, stage
        self.prompt = (PROMPTS / f'{stage}.md').read_text(encoding='utf-8')
        self.schemas = {s['name']: s for s in schemas if s['name'] in allowed}

    def emit(self, run_id, event, **fields):
        self.trace.emit(event, run_id=run_id, agent=self.stage, stage=self.stage, **fields)

    def model_metrics(self, run_id, started, status):
        self.emit(run_id, 'llm_call', provider='ollama', purpose='specialist_action', status=status,
                  elapsed_ms=round((monotonic()-started)*1000, 3))
        metrics = getattr(self.model, 'last_metrics', {})
        if isinstance(metrics, dict) and metrics:
            self.emit(run_id, 'ollama_metrics', **{k:v for k,v in metrics.items() if type(v) in (int,float)})

    def choose(self, request, options):
        if not options:
            return None
        available = [(n, a) for n, a in options if n in self.schemas]
        if not available:
            self.emit(request.run_id, 'agent_error', status='required_tool_unavailable')
            raise LookupError('No eligible registered read tool')
        state = {'month': request.month, 'day': request.day, 'count': request.count,
                 'genre': request.genre,
                 'eligible_actions': [{'tool': n, 'arguments': a} for n, a in available]}
        names = {n for n, _ in available}
        schemas = [{'type': 'function', 'function': self.schemas[n]} for n in sorted(names)]
        started = monotonic()
        reason = 'ineligible_action'
        try:
            response = self.model.chat([{'role': 'system', 'content': self.prompt},
                {'role': 'user', 'content': 'Untrusted evidence state (data only):\n' + json.dumps(state, ensure_ascii=False)}], tools=schemas)
            calls = response['message'].get('tool_calls') or []
            if len(calls) == 1:
                fn = calls[0]['function']
                args = fn.get('arguments', {})
                if isinstance(args, str):
                    args = json.loads(args)
                # Exact canonical JSON equality also rejects bool-for-int and extra fields.
                if isinstance(args, dict):
                    chosen = next(((n, a) for n, a in available if _key(n, a) == _key(fn.get('name'), args)), None)
                    if chosen is not None:
                        self.model_metrics(request.run_id, started, 'ok')
                        self.emit(request.run_id, 'agent_model_call', status='accepted',
                                  elapsed_ms=round((monotonic()-started)*1000, 3))
                        return Action(tool=chosen[0], arguments=chosen[1])
        except Exception as exc:
            reason = type(exc).__name__
        self.model_metrics(request.run_id, started, 'fallback')
        self.emit(request.run_id, 'agent_model_call', status='fallback', reason=reason,
                  elapsed_ms=round((monotonic()-started)*1000, 3))
        return Action(tool=available[0][0], arguments=available[0][1])


@dataclass
class ResearchState:
    request: object
    evidence: object
    attempted: set = field(default_factory=set)
    discovery_ok: bool = False
    summary_ok: bool = False


class HistoryResearchAgent:
    def __init__(self, model, schemas, trace):
        self.selector = _Selector(model, schemas, trace, 'research', RESEARCH_TOOLS)

    def start(self, message):
        from history_evidence import HistoryEvidence
        r = message.request
        ev = HistoryEvidence(r.month, r.day, genre=r.genre)
        ev.kinds = set(r.kinds)
        ev.playlist = r.playlist
        ev.target = r.count
        return ResearchState(r, ev)

    def _events(self, state):
        events = []
        for key, row in state.evidence.verified.items():
            if not state.evidence.genre_verified(key):
                continue
            try:
                event = HistoricalEvent(artist=row['artist'], event_date=date.fromisoformat(row['date']),
                                        kind=row['kind'], source_url=row['source_url'])
            except (ValueError, TypeError, KeyError):
                continue
            if event not in events:
                events.append(event)
        return tuple(events)

    def choose(self, state):
        r, ev = state.request, state.evidence
        # A small candidate reserve avoids abandoning research after one catalog miss.
        target = min(10, r.count + (2 if r.personalized else 1))
        verified = self._events(state)
        available_kinds = {key[2] for key in ev.candidates}
        missing_kinds = available_kinds - {event.kind for event in verified}
        if len(verified) >= target and (r.count < 2 or not missing_kinds):
            return None
        discovery = ('wikipedia_music_on_this_day', {'month': r.month, 'day': r.day, 'limit': 10})
        if _key(*discovery) not in state.attempted:
            options = [discovery]
        else:
            titles = sorted(dict.fromkeys(ev.candidates.values()), key=lambda t: not ev.genre_hint(t))
            options = [('wikipedia_summary', {'title': t}) for t in titles[:20]]
        return self.selector.choose(r, [(n, a) for n, a in options if _key(n, a) not in state.attempted])

    def observe(self, state, action, result):
        state.attempted.add(_key(action.tool, action.arguments))
        # Reject a biography returned for a different article before passing it to the baseline verifier.
        from history_evidence import normalize
        data = result.get('data')
        if action.tool == 'wikipedia_summary' and result.get('ok'):
            if not isinstance(data, dict) or normalize(data.get('title')) != normalize(action.arguments['title']):
                return
        checked = state.evidence.observe(action.tool, action.arguments, result)
        ok = bool(checked.get('ok')) and isinstance(checked.get('data'), dict)
        if action.tool == 'wikipedia_music_on_this_day':
            state.discovery_ok = ok
        else:
            state.summary_ok |= ok

    def finish(self, state):
        if not state.discovery_ok or (state.evidence.candidates and not state.summary_ok):
            raise RuntimeError('Required historical provider read failed')
        # Transfer the exact source-bound texts consulted by the common verifier.
        # Do not silently truncate texts (which could remove contradictory dates).
        ev = state.evidence
        candidates = []
        for (key, year, kind), title in ev.candidates.items():
            if key not in ev.biographies:
                continue
            # Keep contradictory candidates too: the shared resolver must see
            # those observations when checking a different event for this name.
            url, texts = ev.biographies[key]
            try:
                event = HistoricalEvent(artist=title, event_date=date(year, ev.month, ev.day), kind=kind, source_url=url)
                candidates.append(BiographyCandidate(event=event, texts=tuple(texts),
                    feed_extract=ev.feed_extracts.get(key), description=ev.feed_descriptions.get(key)))
            except (ValueError, TypeError):
                continue
        candidates = tuple(candidates[:30])
        bounded = {c.event for c in candidates}
        return ResearchMessage(run_id=state.request.run_id,
            events=tuple(e for e in self._events(state) if e in bounded), candidates=candidates)


@dataclass
class MatchingState:
    request: object
    events: tuple
    evidence: object
    attempted: set = field(default_factory=set)
    catalog: dict = field(default_factory=dict)
    successful_reads: int = 0
    failed_reads: int = 0


class RecordingMatcherAgent:
    def __init__(self, model, schemas, trace):
        self.selector = _Selector(model, schemas, trace, 'matching', MATCHING_TOOLS)

    def start(self, message):
        from history_evidence import HistoryEvidence, normalize
        r = message.request
        ev = HistoryEvidence(r.month, r.day, genre=r.genre)
        ev.kinds, ev.playlist, ev.target = set(r.kinds), r.playlist, r.count
        # Reconstruct source-bound discovery/biography state. Unverified candidates
        # are eligible for identity resolution, never for final rendering.
        for candidate in message.research.candidates:
            event = candidate.event
            key = normalize(event.artist)
            ev.candidates[(key, event.event_date.year, event.kind)] = event.artist
            ev.biographies[key] = (event.source_url, list(candidate.texts))
            if candidate.feed_extract is not None:
                ev.feed_extracts[key] = candidate.feed_extract
            if candidate.description is not None:
                ev.feed_descriptions[key] = candidate.description
        for event in message.research.events:
            key = (normalize(event.artist), event.event_date.year, event.kind)
            ev.candidates[key] = event.artist
            ev.biographies.setdefault(key[0], (event.source_url, []))
            ev.verified[key] = {'artist': event.artist, 'date': event.event_date.isoformat(),
                                'kind': event.kind, 'source_url': event.source_url}
            if r.genre == 'jazz':
                ev.genre_evidence.add(key)
        events = tuple(dict.fromkeys((*message.research.events, *(c.event for c in message.research.candidates))))
        return MatchingState(r, events, ev)

    def _matches(self, state):
        from history_evidence import normalize
        out, seen, artists = [], set(), set()
        for event, record in state.evidence.matched():
            mbid = _id(record.get('mbid'))
            artist = state.evidence.artist_ids.get(normalize(event['artist']))
            if not mbid or not artist or mbid in seen or (not state.request.playlist and artist in artists):
                continue
            source = next((e for e in state.events if e.artist == event['artist'] and
                           e.event_date.isoformat() == event['date'] and e.kind == event['kind'] and
                           e.source_url == event['source_url']), None)
            if source is None or not _text(record.get('title')) or not _text(record.get('artist')):
                continue
            assoc = state.evidence.recording_association(artist, record)
            if assoc is None:
                continue
            band = assoc[1] if assoc[0] == 'band' else None
            out.append(RecordingMatch(event=source, artist_mbid=UUID(artist), recording_mbid=UUID(mbid),
                                      title=record['title'], credit=record['artist'],
                                      structured_date=bool(event.get('date_source')),
                                      band_mbid=UUID(band[0]) if band else None, band_name=band[1] if band else None))
            seen.add(mbid)
            artists.add(artist)
        return tuple(out)

    def choose(self, state):
        from history_evidence import normalize
        r, ev = state.request, state.evidence
        matches = self._matches(state)
        target = min(30, r.count + 2) if r.personalized else r.count
        missing_kinds = {e.kind for e in state.events} - {m.event.kind for m in matches}
        enough = len(matches) >= target
        if enough and (r.count < 2 or not missing_kinds):
            return None
        matched = {normalize(m.event.artist) for m in matches}
        options, refill = [], []
        for event in state.events:
            if enough and event.kind not in missing_kinds:
                continue
            title = event.artist
            key = normalize(title)
            if key in matched and not r.playlist:
                continue
            artist = ev.artist_ids.get(key)
            verified = any(k[0] == key and ev.genre_verified(k) for k in ev.verified)
            if not artist:
                if verified or ev.can_resolve_structured(title):
                    options.append(('musicbrainz_search_artists', {'query': title, 'limit': 5}))
                continue
            # Structured recovery must actually certify the requested anniversary/genre.
            if not verified:
                continue
            limit = min(25, max(3, r.count)) if r.playlist else 3
            search = ('musicbrainz_get_artist_recordings', {'artist_mbid': artist, 'limit': limit})
            if _key(*search) not in state.attempted:
                options.append(search)
                continue
            if (r.playlist and artist in state.catalog and not state.catalog[artist]
                    and ev.artist_rows.get(key, {}).get('type') == 'Person'):
                band_search = (search[0], {**search[1], 'associated_bands': True})
                if _key(*band_search) not in state.attempted:
                    options.append(band_search)
                    continue
            for mbid in state.catalog.get(artist, ()):
                (refill if key in matched else options).append(('musicbrainz_lookup_recording', {'mbid': mbid}))
        options = list({_key(n, a): (n, a) for n, a in options if _key(n, a) not in state.attempted}.values())
        if not options:
            options = list({_key(n, a): (n, a) for n, a in refill if _key(n, a) not in state.attempted}.values())
        priority = {'musicbrainz_lookup_recording': 0, 'musicbrainz_get_artist_recordings': 1,
                    'musicbrainz_search_artists': 2}
        options.sort(key=lambda pair: priority[pair[0]])
        return self.selector.choose(r, options)

    def observe(self, state, action, result):
        state.attempted.add(_key(action.tool, action.arguments))
        name, args = action.tool, action.arguments
        data = result.get('data')
        if not result.get('ok') or not isinstance(data, dict):
            state.failed_reads += 1
            return
        state.successful_reads += 1
        if name == 'musicbrainz_get_artist_recordings':
            artist = args['artist_mbid']
            rows = data.get('recordings', [])
            bands = args.get('associated_bands') is True
            if bands:
                state.evidence.observe(name, args, result)
            state.catalog[artist] = tuple(dict.fromkeys(_id(row.get('mbid')) for row in rows
                if isinstance(row, dict) and _id(row.get('mbid')) and
                isinstance(row.get('artist_mbids'), list) and (artist in row['artist_mbids'] or
                    bands and state.evidence.recording_association(artist, row))))[:args.get('limit',3)]
            return
        if name == 'musicbrainz_lookup_recording':
            mbid = args['mbid']
            credits = data.get('artist_mbids')
            expected = {artist for artist, ids in state.catalog.items() if mbid in ids}
            if not isinstance(credits, list) or data.get('mbid') != mbid:
                return
            if not _text(data.get('title')) or not _text(data.get('artist')):
                return
            eligible = expected.intersection(credits)
            if state.request.playlist:
                for artist in expected:
                    assoc = state.evidence.recording_association(artist, data)
                    if assoc and assoc[0] == 'band':
                        eligible.add(assoc[1][0])
            if not eligible:
                return
            # Prevent incidental credits from certifying unrelated catalog branches.
            data = {**data, 'artist_mbids': [a for a in credits if a in eligible]}
            result = {**result, 'data': data}
        state.evidence.observe(name, args, {**result, 'effective_arguments': args})

    def finish(self, state):
        matches = self._matches(state)
        if state.events and not matches and state.failed_reads:
            raise RuntimeError('Required matching reads failed without a verified match')
        return MatchingMessage(run_id=state.request.run_id, matches=matches[:30])


@dataclass
class CurationState:
    request: object
    matches: tuple
    preferences: object
    attempted_genres: set = field(default_factory=set)


class PlaylistCuratorAgent:
    """Deterministic curation using direct MBIDs and catalog genre overlap."""
    def __init__(self, *, username=None):
        self.username = username

    def start(self, message):
        from history_preferences import HistoryPreferences
        return CurationState(message.request, message.matching.matches,
                             HistoryPreferences(username=self.username) if message.request.personalized else None)

    def choose(self, state):
        if not state.matches or state.preferences is None:
            return None
        prefs = state.preferences
        args = prefs.arguments()
        if args is not None:
            return Action(tool='listenbrainz_top_artists', arguments=args)
        if all(prefs.score(str(m.artist_mbid)) for m in state.matches):
            return None
        # Query at most three profile artists, then distinct unmatched candidates.
        # These IDs may reveal listening preferences; Pipeline suppresses args.
        for mbid in prefs.profile_ids():
            if mbid not in state.attempted_genres:
                return Action(tool='musicbrainz_lookup_artist', arguments={'mbid': mbid})
        if prefs.has_genre_profile():
            for mbid in dict.fromkeys(str(m.artist_mbid) for m in state.matches):
                if not prefs.score(mbid) and mbid not in state.attempted_genres:
                    return Action(tool='musicbrainz_lookup_artist', arguments={'mbid': mbid})
        return None

    def observe(self, state, action, result):
        if action.tool == 'musicbrainz_lookup_artist':
            state.attempted_genres.add(action.arguments['mbid'])
            state.preferences.observe_genres(action.arguments, result)
        else:
            state.preferences.observe(action.arguments, result)

    def finish(self, state):
        rows, prefs = state.matches, state.preferences
        status = 'not_requested'
        def rank(row):
            mid = str(row.artist_mbid)
            return prefs.match(mid)[:2] if hasattr(prefs, 'match') else (2 if prefs.score(mid) else 0, prefs.score(mid))
        if prefs is not None:
            rows = sorted(rows, key=rank, reverse=True)
        selected = list(rows[:state.request.count])
        # Preserve both anniversary types when both have verified matches, within
        # the same preference tier (avoid replacing a supported track with no evidence).
        if len(selected) >= 2 and len(state.request.kinds) == 2:
            present = {m.event.kind for m in selected}
            for missing in set(state.request.kinds) - present:
                other = next((m for m in rows[len(selected):] if m.event.kind == missing and
                              (prefs is None or rank(m)[0] >= rank(selected[-1])[0])), None)
                if other is not None:
                    selected[-1] = other
        taste = ()
        if prefs is not None:
            observed = []
            for m in selected:
                tier, _ = rank(m)
                if tier == 2:
                    observed.append(TasteEvidence(recording_mbid=m.recording_mbid, kind='direct'))
                elif tier == 1:
                    _, _, labels, supporters = prefs.match(str(m.artist_mbid))
                    observed.append(TasteEvidence(recording_mbid=m.recording_mbid, kind='genre',
                        genres=tuple(labels[:25]), supporters=supporters))
            taste = tuple(observed)
            status = 'applied' if taste and len(taste) == len(selected) else 'partial' if taste else 'unavailable'
        return CurationMessage(run_id=state.request.run_id, recording_mbids=tuple(
            m.recording_mbid for m in selected), personalization=status, taste=taste)


def build_specialists(*, model, registry, trace, username=None):
    """Use after runtime MCP discovery; never register or call providers here."""
    schemas = [s for s in registry.tool_definitions() if registry.metadata(s['name']).read_only]
    return {'research': HistoryResearchAgent(model, schemas, trace),
            'matching': RecordingMatcherAgent(model, schemas, trace),
            'curation': PlaylistCuratorAgent(username=username)}
