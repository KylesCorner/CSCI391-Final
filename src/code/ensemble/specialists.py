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
                       RecordingMatch, ResearchMessage)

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
        return ResearchState(r, HistoryEvidence(r.month, r.day, genre=r.genre))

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
        if len(self._events(state)) >= target:
            return None
        discovery = ('wikipedia_music_on_this_day', {'month': r.month, 'day': r.day, 'limit': 10})
        if _key(*discovery) not in state.attempted:
            options = [discovery]
        else:
            titles = sorted(dict.fromkeys(ev.candidates.values()), key=lambda t: not ev.genre_hint(t))
            options = [('wikipedia_summary', {'title': t}) for t in titles[:10]]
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
        return ResearchMessage(run_id=state.request.run_id, events=self._events(state)[:30])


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
        # Research output is the authoritative typed event boundary, not model text.
        for event in message.research.events:
            key = (normalize(event.artist), event.event_date.year, event.kind)
            ev.verified[key] = {'artist': event.artist, 'date': event.event_date.isoformat(),
                                'kind': event.kind, 'source_url': event.source_url}
            if r.genre == 'jazz':
                ev.genre_evidence.add(key)
        return MatchingState(r, message.research.events, ev)

    def _matches(self, state):
        from history_evidence import normalize
        out, seen, artists = [], set(), set()
        for event, record in state.evidence.matched():
            mbid = _id(record.get('mbid'))
            artist = state.evidence.artist_ids.get(normalize(event['artist']))
            if not mbid or not artist or mbid in seen or artist in artists:
                continue
            source = next((e for e in state.events if e.artist == event['artist'] and
                           e.event_date.isoformat() == event['date'] and e.kind == event['kind'] and
                           e.source_url == event['source_url']), None)
            if source is None or not _text(record.get('title')) or not _text(record.get('artist')):
                continue
            out.append(RecordingMatch(event=source, artist_mbid=UUID(artist), recording_mbid=UUID(mbid),
                                      title=record['title'], credit=record['artist']))
            seen.add(mbid)
            artists.add(artist)
        return tuple(out)

    def choose(self, state):
        from history_evidence import normalize
        r, ev = state.request, state.evidence
        matches = self._matches(state)
        target = min(10, r.count + 1) if r.personalized else r.count
        if len(matches) >= target:
            return None
        matched = {normalize(m.event.artist) for m in matches}
        options = []
        for event in state.events:
            title = event.artist
            key = normalize(title)
            if key in matched:
                continue
            artist = ev.artist_ids.get(key)
            if not artist:
                options.append(('musicbrainz_search_artists', {'query': title, 'limit': 5}))
                continue
            search = ('musicbrainz_get_artist_recordings', {'artist_mbid': artist, 'limit': 3})
            if _key(*search) not in state.attempted:
                options.append(search)
                continue
            for mbid in state.catalog.get(artist, ()):
                options.append(('musicbrainz_lookup_recording', {'mbid': mbid}))
        # Complete a partially researched artist before opening new identities, but let model choose.
        options = list({_key(n, a): (n, a) for n, a in options if _key(n, a) not in state.attempted}.values())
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
            state.catalog[artist] = tuple(dict.fromkeys(_id(row.get('mbid')) for row in rows
                if isinstance(row, dict) and _id(row.get('mbid')) and
                isinstance(row.get('artist_mbids'), list) and artist in row['artist_mbids']))[:3]
            return
        if name == 'musicbrainz_lookup_recording':
            mbid = args['mbid']
            credits = data.get('artist_mbids')
            expected = {artist for artist, ids in state.catalog.items() if mbid in ids}
            if not isinstance(credits, list) or not expected.intersection(credits) or data.get('mbid') != mbid:
                return
            if not _text(data.get('title')) or not _text(data.get('artist')):
                return
            # Do not let an incidental extra credit certify an artist whose catalog did not return this recording.
            data = {**data, 'artist_mbids': [a for a in credits if a in expected]}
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


class PlaylistCuratorAgent:
    """Deterministic curation; direct MBID preferences only, no model or writes."""
    def __init__(self, *, username=None):
        self.username = username

    def start(self, message):
        from history_preferences import HistoryPreferences
        return CurationState(message.request, message.matching.matches,
                             HistoryPreferences(username=self.username) if message.request.personalized else None)

    def choose(self, state):
        if not state.matches or state.preferences is None:
            return None
        args = state.preferences.arguments()
        return Action(tool='listenbrainz_top_artists', arguments=args) if args is not None else None

    def observe(self, state, action, result):
        state.preferences.observe(action.arguments, result)

    def finish(self, state):
        rows, prefs = state.matches, state.preferences
        status = 'not_requested'
        if prefs is not None:
            rows = sorted(rows, key=lambda m: prefs.score(str(m.artist_mbid)), reverse=True)
            # A personalized playlist contains only rows with direct positive evidence.
            supported = [m for m in rows if prefs.score(str(m.artist_mbid)) > 0]
            if supported:
                rows, status = supported, 'applied'
            else:
                status = 'unavailable'
        return CurationMessage(run_id=state.request.run_id, recording_mbids=tuple(
            m.recording_mbid for m in rows[:state.request.count]), personalization=status)


def build_specialists(*, model, registry, trace, username=None):
    """Use after runtime MCP discovery; never register or call providers here."""
    schemas = [s for s in registry.tool_definitions() if registry.metadata(s['name']).read_only]
    return {'research': HistoryResearchAgent(model, schemas, trace),
            'matching': RecordingMatcherAgent(model, schemas, trace),
            'curation': PlaylistCuratorAgent(username=username)}
