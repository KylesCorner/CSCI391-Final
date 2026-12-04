"""Offline artist search policy tests; no provider credentials required."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from history_evidence import HistoryEvidence, execute_history_artist_search
from history_diagnostics import history_report

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
NAME = 'Example Musician'
TOOL = 'musicbrainz_search_artists'


def result(*ids):
    return {'ok': True, 'tool': TOOL, 'data': {'artists': [
        {'name': NAME, 'mbid': i} for i in ids]}}


@pytest.mark.parametrize('args,expected', [({'limit': 1}, 5), ({'limit': 4}, 5), ({}, 5), ({'limit': 8}, 8)])
def test_provider_floor_and_provenance(args, expected):
    original = {'query': NAME, **args}
    calls = []
    def provider(name, arguments):
        calls.append((name, dict(arguments)))
        return result(A)
    out = execute_history_artist_search(provider, original)
    assert original == {'query': NAME, **args}
    assert calls == [(TOOL, {'query': NAME, 'limit': expected})]
    assert out['effective_arguments'] == calls[0][1]
    ev = HistoryEvidence(11, 21)
    observed = ev.observe(TOOL, original, out)
    assert observed['data']['history_artist_identity']['effective_limit'] == expected
    assert ev.artist_ids[NAME.lower()] == A


def test_narrow_search_without_enforcement_rejected():
    ev = HistoryEvidence(11, 21)
    out = ev.observe(TOOL, {'query': NAME, 'limit': 1}, result(A))
    assert not ev.artist_ids
    assert out['data']['history_artist_identity']['status'] == 'insufficient_search_limit'


def test_ambiguity_cannot_be_erased_by_retry():
    ev = HistoryEvidence(11, 21)
    args = {'query': NAME, 'limit': 5}
    ev.observe(TOOL, args, result(A))
    assert ev.artist_ids
    ev.observe(TOOL, args, result(A, B))
    assert not ev.artist_ids
    out = ev.observe(TOOL, args, result(A))
    assert not ev.artist_ids
    assert out['data']['history_artist_identity']['status'] == 'ambiguous'


def test_distinct_ids_across_calls_are_ambiguous():
    ev = HistoryEvidence(11, 21)
    args = {'query': NAME, 'limit': 5}
    ev.observe(TOOL, args, result(A))
    ev.observe(TOOL, args, result(B))
    assert not ev.artist_ids


def test_duplicate_rows_not_ambiguous():
    ev = HistoryEvidence(11, 21)
    ev.observe(TOOL, {'query': NAME, 'limit': 5}, result(A, A))
    assert ev.artist_ids[NAME.lower()] == A


def test_diagnostics_replay_actual_limit():
    args = {'query': NAME, 'limit': 1}
    out = execute_history_artist_search(lambda *_: result(A), args)
    log = [{'tool': 'wikipedia_music_on_this_day', 'arguments': {}, 'result': {
        'ok': True, 'data': {'month': 11, 'day': 21, 'matches': [
            {'type': 'deaths', 'year': 2017, 'article': {'title': NAME}}]}}},
        {'tool': TOOL, 'arguments': args, 'result': out}]
    report = history_report(11, 21, log)
    assert 'limit=5' in report
    assert 'Artist identity: PASS' in report
    assert 'not a proof of global uniqueness' in report
