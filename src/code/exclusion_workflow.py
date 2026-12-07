"""Evidence-driven stages for the existing own-account seven-day request.

Only discovery is model-selected. All identity verification, account binding,
window checks and final source selection are derived from current-turn data.
Every provider operation still passes through the normal ReAct executor.
"""
from __future__ import annotations

from copy import deepcopy
import json
import os

from recent_exclusion import CHECK, certificates, _identity, _uuid

RECOMMEND = 'listenbrainz_recommend_recordings'
ARTISTS = 'musicbrainz_search_artists'
ARTIST_RECORDINGS = 'musicbrainz_get_artist_recordings'
SEARCH = 'musicbrainz_search_recordings'
FIND = 'musicbrainz_find_recordings'
VERIFY = 'verify_recordings'
DISCOVERY = frozenset({RECOMMEND, ARTISTS, ARTIST_RECORDINGS, SEARCH, FIND})
TOOLS = DISCOVERY | {VERIFY, CHECK}
MAX_DISCOVERY_ACTIONS = 3
MAX_OVERSAMPLED_CANDIDATES = 10
MAX_CANDIDATES = 25


def action(name, args):
    return {'message': {'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


class ExclusionWorkflow:
    def __init__(self, count, trace=None):
        self.count = count
        self.account = os.getenv('LISTENBRAINZ_USER', '').strip()
        self.limit = min(MAX_CANDIDATES, max(count, min(MAX_OVERSAMPLED_CANDIDATES, 2 * count)))
        self.trace = trace
        self.log = []
        self.discovery_actions = 0
        self.attempted = set()
        self.artist_ids = set()
        self.candidate_ids = []
        self.candidate_artist = None
        self.checked = False
        self.verified = False
        self.candidates = []

    def emit(self, stage, **fields):
        if self.trace is not None:
            self.trace.emit('recent_exclusion_workflow', stage=stage, **fields)

    def observe(self, name, args, result):
        self.log.append({'tool': name, 'arguments': deepcopy(args), 'result': result})
        data = result.get('data') if result.get('ok') is True else None
        if name == CHECK:
            self.checked = True
            self.emit('check', ok=result.get('ok') is True,
                      complete=isinstance(data, dict) and data.get('window_complete') is True)
            return
        if name == VERIFY:
            self.verified = True
            rows = data.get('recordings') if isinstance(data, dict) else None
            requested = set(self.candidate_ids)
            seen = set()
            if isinstance(rows, list):
                for row in rows:
                    identity = _identity(row)
                    if not identity or identity[0] not in requested or identity[0] in seen:
                        continue
                    if self.candidate_artist and self.candidate_artist not in (row.get('artist_mbids') or []):
                        continue
                    mid, title, artist = identity
                    self.candidates.append({'mbid': mid, 'title': title, 'artist': artist})
                    seen.add(mid)
            self.emit('verify', verified=len(self.candidates))
            return
        if not isinstance(data, dict):
            return
        if name == ARTISTS:
            rows = data.get('artists')
            if isinstance(rows, list):
                self.artist_ids.update(mid for row in rows if isinstance(row, dict)
                                       and (mid := _uuid(row.get('mbid'))))
            return
        if name not in DISCOVERY or (name == RECOMMEND and (data.get('username') != self.account or data.get('available') is False)):
            return
        rows = data.get('recordings')
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            mid = _uuid(row.get('recording_mbid' if name == RECOMMEND else 'mbid'))
            if name == ARTIST_RECORDINGS and args.get('artist_mbid') not in (row.get('artist_mbids') or []):
                continue
            if mid and mid not in self.candidate_ids:
                self.candidate_ids.append(mid)
                if len(self.candidate_ids) >= self.limit:
                    break
        if name == ARTIST_RECORDINGS:
            self.candidate_artist = args.get('artist_mbid')
        self.emit('discover', tool=name, candidates=len(self.candidate_ids))

    def finish(self, reason):
        eligible = certificates(self.log, self.account)
        sources = [mid for mid in self.candidate_ids if mid in eligible][:self.count]
        complete = len(sources) == self.count
        self.emit('finish', reason=reason, certified=len(sources), requested=self.count)
        # This is an internal draft; the mandatory gate renders the user answer.
        return action('final_answer', {'status': 'answered' if complete else 'answered_low_confidence',
            'answer': 'Selection complete.' if complete else 'Insufficient certified recordings: ' + reason,
            'confidence': 'medium' if complete else 'low', 'sources': sources})

    def chat(self, model_chat, history, tools, *, _correcting=False):
        available = {spec['name']: spec for spec in tools}
        if not self.account or self.account == 'LISTENBRAINZ_USER':
            return self.finish('configured account unavailable')
        if self.checked:
            return self.finish('history checked')
        if self.verified:
            if not self.candidates or CHECK not in available:
                return self.finish('no verified candidate identities')
            # The executor, never the LLM, supplies account and canonical metadata.
            return action(CHECK, {'username': self.account, 'candidates': self.candidates})
        if self.candidate_ids:
            if VERIFY not in available:
                return self.finish('verification unavailable')
            return action(VERIFY, {'recording_mbids': self.candidate_ids})
        if self.discovery_actions >= MAX_DISCOVERY_ACTIONS:
            return self.finish('bounded discovery exhausted')
        # Only the model's discovery decision is required. No verification or
        # final-answer schema is exposed during discovery.
        choices = []
        for name, spec in available.items():
            if name not in DISCOVERY or (name == ARTIST_RECORDINGS and not self.artist_ids):
                continue
            if name == RECOMMEND and any(row['tool'] == RECOMMEND for row in self.log):
                continue
            spec = deepcopy(spec)
            if name == RECOMMEND:
                # Current CF endpoint documents count/offset, not artist_type.
                # Unfiltered candidate discovery is sufficient for exclusion.
                for field in ('username', 'artist_type'):
                    spec['parameters']['properties'].pop(field, None)
                spec['parameters']['required'] = [key for key in spec['parameters'].get('required', [])
                                                   if key not in ('username', 'artist_type')]
            choices.append(spec)
        if not choices:
            return self.finish('discovery tools unavailable')
        notice = ('Choose exactly one discovery tool. For an unspecified recording selection, prefer personalized '
                  'ListenBrainz recommendations. If unavailable, choose a meaningful catalog search. Preserve all '
                  'requested artist, genre, and title constraints; do not use general recommendations for a specific '
                  'artist, genre, title or explicit recommendation-type constraint. Recommendations are unfiltered; omit artist_type. '
                  'Never invent MBIDs, use empty or wildcard-only queries, or emit an answer. '
                  'For artist-only selection, resolve the artist first, then use an observed artist MBID. '
                  'The executor handles verification, own-account history checks and final selection.')
        if _correcting:
            notice += (' Your last discovery decision was rejected before execution. The recommendation '
                       'operation is unavailable for this turn. Choose one of the offered catalog tools '
                       'with valid arguments and preserve the original user constraints.')
        # Keep the system instruction in the leading system message. Do not
        # mutate the authoritative conversation or inject a late system role.
        if history and history[0].get('role') == 'system':
            projected = [{**history[0], 'content': history[0]['content'] + '\n' + notice}, *history[1:]]
        else:
            projected = [{'role': 'system', 'content': notice}, *history]
        response = model_chat(projected, tools=choices)
        self.discovery_actions += 1
        try:
            calls = response['message']['tool_calls']
            if not isinstance(calls, list) or len(calls) != 1:
                raise ValueError
            function = calls[0]['function']
            name, args = function['name'], function.get('arguments', {})
            if isinstance(args, str):
                args = json.loads(args)
            if not isinstance(args, dict) or name not in {spec['name'] for spec in choices}:
                raise ValueError
            args = dict(args)
            if name == RECOMMEND:
                # Defensive normalization even if the model emits hidden legacy fields.
                args.pop('artist_type', None)
                args['username'] = self.account
                args['count'] = self.limit
            else:
                args['limit'] = min(5, self.limit) if name == ARTISTS else self.limit
                if name in (SEARCH, ARTISTS):
                    query = args.get('query')
                    if not isinstance(query, str) or not any(c.isalnum() for c in query):
                        raise ValueError
                if name == ARTIST_RECORDINGS:
                    mid = _uuid(args.get('artist_mbid'))
                    if mid not in self.artist_ids:
                        raise ValueError
                    args['artist_mbid'] = mid
            signature = json.dumps([name, args], sort_keys=True)
            if signature in self.attempted:
                raise ValueError
            self.attempted.add(signature)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            self.emit('discovery_rejected', reason='invalid_or_repeated_action')
            # A failed/empty recommendation may cause a stale tool choice or
            # an invalid final draft. Give it one correction within the same
            # bounded discovery inference budget, without dispatching bad args.
            if (not _correcting and self.discovery_actions < MAX_DISCOVERY_ACTIONS
                    and any(row['tool'] == RECOMMEND for row in self.log)):
                self.emit('discovery_correction', remaining=MAX_DISCOVERY_ACTIONS-self.discovery_actions)
                return self.chat(model_chat, history, tools, _correcting=True)
            return self.finish('model did not select a valid new discovery action')
        self.emit('discovery_action', tool=name)
        return action(name, args)
