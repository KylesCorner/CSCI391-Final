"""Conservative turn-local confidence recovery; never retries an operation."""
from __future__ import annotations

import os
from copy import deepcopy

# Only known read-only provider operations. Do not infer safety from a prefix.
READS = frozenset({
    'listenbrainz_recent_listens', 'listenbrainz_top_artists',
    'listenbrainz_sitewide_top_artists', 'listenbrainz_get_listen_count',
    'listenbrainz_get_playing_now', 'listenbrainz_recommend_recordings',
    'musicbrainz_search_artists', 'musicbrainz_lookup_artist',
    'musicbrainz_get_artist_recordings', 'musicbrainz_search_recordings',
    'musicbrainz_find_recordings', 'musicbrainz_lookup_recording',
    'musicbrainz_get_artist_relationships',
})
ACCOUNT_READS = frozenset(n for n in READS if n.startswith('listenbrainz_')
                          and n != 'listenbrainz_sitewide_top_artists')


def _scope(name, args, account):
    effective = dict(args)
    if name in ACCOUNT_READS and account and effective.get('username') in (None, 'LISTENBRAINZ_USER'):
        effective['username'] = account
    return effective


class RecoveryEvidence:
    """Track recoverable failures individually, leaving all others sticky.

    Exact same-scope recovery of typed transient read failures is allowed.
    A resource error can only recover when it used the reserved account sentinel
    and a subsequent read explicitly uses the configured account. No automatic
    dispatch, retry, budget change, or upgrade of the model's own confidence.
    """
    def __init__(self):
        self.account = os.getenv('LISTENBRAINZ_USER', '').strip()
        self.pending = []
        self.sticky = False

    @property
    def unresolved(self):
        return self.sticky or bool(self.pending)

    def observe(self, name, args, result, *, cache_hit=False):
        details = result.get('error_details') or {}
        if not isinstance(details, dict):
            details = {}
        if not result.get('ok'):
            transient = result.get('error_category') == 'transient' and details.get('operation') == 'read'
            sentinel = (name in ACCOUNT_READS and bool(self.account)
                        and args.get('username') == 'LISTENBRAINZ_USER'
                        and result.get('error_category') == 'resource'
                        and details.get('operation') == 'read' and details.get('status_code') == 404)
            if (name in READS and details.get('outcome_unknown') is not True
                    and (transient or sentinel)):
                self.pending.append((name, deepcopy(args), 'account_sentinel' if sentinel else 'same_scope_read'))
            else:
                self.sticky = True
            return []
        if cache_hit or name not in READS or not isinstance(result.get('data'), dict) or not result['data']:
            return []
        effective = _scope(name, args, self.account)
        if name in ACCOUNT_READS and (not effective.get('username') or
                                       result['data'].get('username') != effective['username']):
            return []
        # A successful envelope announcing unavailable statistics or an empty
        # partial result is not proof that the requested read has recovered.
        if result['data'].get('available') is False or result['data'].get('truncated') is True:
            return []
        remaining, recovered = [], []
        for failed_name, failed_args, reason in self.pending:
            same = failed_name == name and _scope(name, failed_args, self.account) == effective
            if reason == 'account_sentinel':
                same = same and args.get('username') == self.account
            if same:
                recovered.append(reason)
            else:
                remaining.append((failed_name, failed_args, reason))
        self.pending = remaining
        return recovered
