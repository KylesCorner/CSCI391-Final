"""Opt-in bounded orchestration of existing history primitives.

Only a controller-approved lead action can start a group. Each child is
checked again against the live evidence state and executed by the same read-
only registry and validators as the lead. Child records remain replayable.
This counts primitive operations, not hidden HTTP attempts inside a provider.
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
        # Preserve the old tool budget as a cap on all primitive reads, not
        # merely the smaller count of composite actions. Reserve finalization.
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
        """Run one eligible lead and bounded, dependent operations.

        execute_one(name, args, expected_artist=None) must enforce registry,
        policy, argument and evidence validation for *each* primitive read.
        """
        if not self.remaining_reads or not self.flow._allowed(name, arguments, self.flow._options()):
            return {'ok': False, 'tool': name, 'error': 'History action is unavailable or its budget is exhausted', 'error_category': 'resource'}
        # A batch would hide several recording lookups. It is not offered on
        # the composite route; use the independent lookup primitive instead.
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
        # The preference controller, not the model, chooses the configured
        # account and the next eligible range. No same-range retry is added.
        if name == TOOL:
            for _ in range(3):
                options = self.flow._options()
                if not options or options[0][0] != TOOL:
                    break
                if read(*options[0], child=True) is None:
                    break
        # Enrich the bounded taste profile immediately after discovery; the
        # original controller exposes profile IDs only after the feed exists.
        elif name == 'wikipedia_music_on_this_day' and ev.preferences is not None:
            for _ in range(3):
                options = self.flow._options()
                if not options or options[0][0] != GENRE_TOOL or options[0][1].get('mbid') not in ev.preferences.profile_ids():
                    break
                if read(*options[0], child=True) is None:
                    break
        # The model chose an eligible artist search. A genre read can follow
        # only if the authoritative validator resolves exactly one identity.
        elif name == 'musicbrainz_search_artists' and ev.preferences is not None:
            artist = ev.artist_ids.get(normalize(arguments.get('query')))
            if artist:
                args = {'mbid': artist}
                if (GENRE_TOOL, args) in self.flow._options():
                    read(GENRE_TOOL, args, child=True)
        # The model chose catalog discovery. Preserve the result immediately;
        # look up at most three discovered recordings, independently, stopping
        # when the intended artist has a nonduplicate verified match.
        elif name == 'musicbrainz_get_artist_recordings':
            artist = arguments.get('artist_mbid')
            for mbid in self.flow.catalog.get(artist, ())[:3]:
                if any(ev.artist_ids.get(normalize(event['artist'])) == artist for event, _ in ev.matched()):
                    break
                if not self.remaining_reads:
                    break
                args = {'mbid': mbid}
                if ('musicbrainz_lookup_recording', args) not in self.flow._options():
                    continue
                read('musicbrainz_lookup_recording', args, expected_artist=artist, child=True)
        # Keep root status truthful. A child may succeed while the lead fails,
        # or vice versa; child statuses are independently visible and replayed.
        if children:
            # A recovered malformed statistics response is an unsuccessful
            # primitive but a successful profile-selection operation. Keep
            # the original failure in replay and avoid falsely lowering the
            # executor's confidence solely for a successfully recovered read.
            if name == TOOL and not primary.get('ok') and ev.preferences.status == 'available':
                primary = {'ok': True, 'tool': name,
                           'data': {'available': True, 'selected_range': ev.preferences.time_range},
                           'history_primary': primary,
                           'history_children': children,
                           'history_group_status': 'recovered'}
            else:
                primary = {**primary, 'history_children': children}
        return primary


def expand_history_log(log):
    """Replay child evidence in original execution order, once per read."""
    for entry in log:
        result = entry.get('result', {})
        children = result.get('history_children', [])
        original = result.get('history_primary')
        yield {**entry, 'result': original if isinstance(original, dict) else {k: v for k,v in result.items() if k != 'history_children'}}
        if isinstance(children, list):
            yield from children
