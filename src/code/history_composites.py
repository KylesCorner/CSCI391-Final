"""Bounded orchestration of the existing historical read primitives.

Each child is checked by the workflow and charged against the primitive
budget. Composite batching never hides provider lookups.
"""
from __future__ import annotations
from time import monotonic
from history_evidence import normalize
from history_preferences import TOOL, GENRE_TOOL


class HistoryComposites:
    def __init__(self, workflow, *, max_steps, max_tool_calls, read_trace=None):
        self.flow = workflow
        self.max_steps = max_steps
        self.max_tool_calls = max_tool_calls
        self.steps = 0
        self.primitive_calls = 0
        self.model_calls = 0
        self.budget_limited = False
        self.read_trace = read_trace

    @property
    def remaining_reads(self):
        return max(0, self.max_tool_calls - 1 - self.primitive_calls)

    def chat(self, model, messages, tools):
        self.steps += 1
        if not self.flow._ready() and (self.steps >= self.max_steps or not self.remaining_reads):
            if self.flow._options():
                self.budget_limited = True
                return self.flow._finish('reserved_finalization_budget')
        def counted_model(*args, **kwargs):
            self.model_calls += 1
            started = monotonic()
            try:
                result = model(*args, **kwargs)
            except Exception:
                self.flow.emit('history_model_call', status='error', elapsed_ms=round((monotonic()-started)*1000,3))
                raise
            self.flow.emit('history_model_call', status='ok', elapsed_ms=round((monotonic()-started)*1000,3))
            return result
        return self.flow.chat(counted_model, messages, tools)

    def execute(self, name, arguments, execute_one):
        if not self.remaining_reads or not self.flow._allowed(name, arguments, self.flow._options()):
            return {'ok': False, 'tool': name, 'error': 'History action is unavailable or its budget is exhausted', 'error_category': 'resource'}
        if name == 'verify_recordings':
            return {'ok': False, 'tool': name, 'error': 'Composite history uses individual recording lookups', 'error_category': 'input'}
        children = []

        def read(tool, args, *, expected_artist=None, child=False):
            if not self.remaining_reads or not self.flow._allowed(tool, args, self.flow._options()):
                return None
            self.primitive_calls += 1
            started = monotonic()
            result = execute_one(tool, args, expected_artist=expected_artist)
            if child:
                children.append({'tool': tool, 'arguments': dict(args), 'result': result})
            if self.read_trace:
                self.read_trace(tool, args, result, round((monotonic()-started)*1000,3), child)
            return result

        primary = read(name, arguments)
        if primary is None:
            return {'ok': False, 'tool': name, 'error': 'History read budget exhausted', 'error_category': 'resource'}
        ev = self.flow.evidence
        if name == TOOL:
            for _ in range(3):
                options = self.flow._options()
                if not options or options[0][0] != TOOL:
                    break
                if read(*options[0], child=True) is None:
                    break
        elif name == 'wikipedia_music_on_this_day' and ev.preferences is not None and not ev.events_only:
            for _ in range(3):
                options = self.flow._options()
                if not options or options[0][0] != GENRE_TOOL or options[0][1].get('mbid') not in ev.preferences.profile_ids():
                    break
                if read(*options[0], child=True) is None:
                    break
        elif name == 'musicbrainz_search_artists' and ev.preferences is not None:
            artist = ev.artist_ids.get(normalize(arguments.get('query')))
            if artist:
                args = {'mbid': artist}
                if (GENRE_TOOL, args) in self.flow._options():
                    read(GENRE_TOOL, args, child=True)
        elif name == 'musicbrainz_get_artist_recordings':
            artist = arguments.get('artist_mbid')
            # First obtain one independently verified track per artist. The
            # workflow can subsequently revisit unused candidate IDs, rather
            # than treating a matched artist as permanently finished.
            target = 2 if ev.playlist and self.flow.count >= 6 else 1
            for mbid in self.flow.catalog.get(artist, ())[:4 if target == 2 else 3]:
                if self.flow.artist_match_count(artist) >= target or not self.remaining_reads:
                    break
                args = {'mbid': mbid}
                if ('musicbrainz_lookup_recording', args) not in self.flow._options():
                    continue
                read('musicbrainz_lookup_recording', args, expected_artist=artist, child=True)
        elif name == 'musicbrainz_lookup_recording' and ev.playlist:
            # Refill in small bounded groups. Each next action remains eligible
            # under the same evidence controller and plan; no hidden API work.
            for _ in range(3):
                options = self.flow._options()
                if not options or options[0][0] != 'musicbrainz_lookup_recording' or not self.remaining_reads:
                    break
                next_tool, args = options[0]
                if read(next_tool, args, child=True) is None:
                    break
        if children:
            if name == TOOL and not primary.get('ok') and ev.preferences.status == 'available':
                primary = {'ok': True, 'tool': name,
                           'data': {'available': True, 'selected_range': ev.preferences.time_range},
                           'history_primary': primary, 'history_children': children, 'history_group_status': 'recovered'}
            else:
                primary = {**primary, 'history_children': children}
        return primary


def expand_history_log(log):
    for entry in log:
        result = entry.get('result', {})
        children = result.get('history_children', [])
        original = result.get('history_primary')
        yield {**entry, 'result': original if isinstance(original, dict) else {k: v for k,v in result.items() if k != 'history_children'}}
        if isinstance(children, list):
            yield from children
