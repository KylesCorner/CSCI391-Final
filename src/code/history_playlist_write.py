"""Explicit, separately approved historical playlist creation.

Historical research is read-only. Only the already verified selection may
be passed to the existing create_playlist registry handler, once, after
exact-argument approval. No provider retries or model-controlled write args.
"""
from __future__ import annotations
import calendar
from hashlib import sha256
from time import monotonic
from execution import RunStatus
from history_request import save_requested
from history_evidence import _valid_mbid


def reserve_write(prompt, runtime_mode, max_steps, max_tool_calls):
    return bool(save_requested(prompt) and runtime_mode == 'online' and max_steps >= 2 and max_tool_calls >= 2)


def _note(result, message, *, failed=True):
    result.answer += '\n\nPlaylist creation: ' + message
    if failed and result.status in {RunStatus.ANSWERED, RunStatus.LOW_CONFIDENCE}:
        result.status, result.confidence = RunStatus.LOW_CONFIDENCE, 'low'
    return result


def create_verified_history_playlist(result, evidence, prompt, *, reserved, registry, approve,
                                     session_context, trace, runtime_mode='online'):
    if not save_requested(prompt):
        return result
    if runtime_mode != 'online':
        return _note(result, 'Unavailable in offline mode. No playlist was saved.')
    if not reserved:
        return _note(result, 'No write budget was reserved. No playlist was saved.')
    if result.status not in {RunStatus.ANSWERED, RunStatus.LOW_CONFIDENCE}:
        return _note(result, 'Research did not terminate normally. No playlist was saved.')
    if session_context.denial('create_playlist'):
        return _note(result, 'The active session prohibits playlist changes. No playlist was saved.')
    rows = evidence.selected_rows()
    ids = [record.get('mbid') for _, record in rows]
    if not ids or len(ids) != len(set(ids)) or not all(_valid_mbid(i) for i in ids):
        return _note(result, 'No complete verified recording selection is available. No playlist was saved.')
    # Same ordered recording selection gets the same title, allowing the
    # existing creation ledger to block uncertain replay / reuse known saves.
    digest = sha256('\n'.join(ids).encode()).hexdigest()[:10]
    title = f'On This Day — {calendar.month_name[evidence.month]} {evidence.day} — {digest}'
    args = {'title': title, 'recording_mbids': ids}
    invalid = registry.argument_error('create_playlist', args)
    if invalid is not None:
        return _note(result, 'The playlist arguments failed validation. No playlist was saved.')
    try:
        approved = approve is not None and approve('create_playlist', {'title': title, 'recording_mbids': list(ids)}) is True
    except Exception:
        approved = False
    trace.emit('approval', tool='create_playlist', approved=approved, scope='historical_verified_selection', track_count=len(ids))
    if not approved:
        return _note(result, 'The exact playlist creation was not approved. No playlist was saved.')
    started = monotonic()
    try:
        outcome = registry.execute_tool('create_playlist', args)
    except Exception as exc:
        # A failure after invocation is not proof that a remote write failed.
        outcome = {'ok': False, 'tool': 'create_playlist', 'error': 'Playlist creation raised ' + type(exc).__name__,
                   'error_category': 'fatal', 'error_details': {'outcome_unknown': True}}
    if not isinstance(outcome, dict) or type(outcome.get('ok')) is not bool:
        outcome = {'ok': False, 'tool': 'create_playlist', 'error': 'Unrecognized write result',
                   'error_category': 'fatal', 'error_details': {'outcome_unknown': True}}
    result.steps += 1
    result.tool_log.append({'tool': 'create_playlist', 'arguments': args, 'result': outcome})
    trace.emit('history_playlist_write', status='ok' if outcome.get('ok') else 'error',
               tool='create_playlist', track_count=len(ids), elapsed_ms=round((monotonic()-started)*1000,3),
               error_category=outcome.get('error_category'), automatic_retry=False)
    if not outcome.get('ok'):
        if (outcome.get('error_details') or {}).get('outcome_unknown'):
            trace.emit('write_outcome_unknown', tool='create_playlist', automatic_retry=False)
            return _note(result, 'The remote write outcome is unknown. Inspect ListenBrainz before retrying.')
        return _note(result, 'The creation handler did not confirm success. Inspect remote state before retrying.')
    data = outcome.get('data')
    mbid = data.get('playlist_mbid') if isinstance(data, dict) else None
    if not _valid_mbid(mbid):
        return _note(result, 'The creation response did not include a valid playlist MBID. Inspect remote state before retrying.')
    url = f'https://listenbrainz.org/playlist/{mbid}'
    result.sources = list(dict.fromkeys([*result.sources, url]))
    if data.get('reused'):
        return _note(result, f'Existing Encore creation reused: {url}. Current remote contents were not read back.', failed=False)
    return _note(result, f'ListenBrainz confirmed creation with {len(ids)} submitted verified recordings: {url}. Remote contents were not read back.', failed=False)
