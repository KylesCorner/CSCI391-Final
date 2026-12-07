"""Regression checks for the D.4 full-suite failures.

Catalog identity observations remain independent of historical certification;
known conflicting biography dates must not open a structured recovery branch.
"""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from history_evidence import HistoryEvidence, execute_history_artist_search
from history_diagnostics import history_report
from history_composites import HistoryComposites
from history_workflow import HistoryWorkflow, TOOLS
from test_history_composites import Fixture, ok

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
R = '33333333-3333-4333-8333-333333333333'
NAME = 'Example Musician'
KEY = NAME.casefold()
TOOL = 'musicbrainz_search_artists'
URL = 'https://en.wikipedia.org/wiki/Example_Musician'


def result(*ids):
    return ok(TOOL, {'artists': [{'name': NAME, 'mbid': i} for i in ids]})


@pytest.mark.parametrize('args,expected', [({'limit': 1}, 5), ({'limit': 4}, 5), ({}, 5), ({'limit': 8}, 8)])
def test_provider_floor_and_catalog_only_identity(args, expected):
    original = {'query': NAME, **args}
    calls = []
    def provider(name, arguments):
        calls.append((name, dict(arguments)))
        return result(A)
    out = execute_history_artist_search(provider, original)
    assert original == {'query': NAME, **args}
    assert calls == [(TOOL, {'query': NAME, 'limit': expected})]
    ev = HistoryEvidence(11, 21)
    observed = ev.observe(TOOL, original, out)
    assert observed['data']['history_artist_identity']['effective_limit'] == expected
    assert ev.artist_ids[KEY] == A
    assert not ev.verified and not ev.matched() and not ev.event_rows()


def test_catalog_ambiguity_persists_across_retries():
    ev = HistoryEvidence(11, 21)
    args = {'query': NAME, 'limit': 5}
    ev.observe(TOOL, args, result(A))
    assert ev.artist_ids[KEY] == A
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


def test_duplicate_rows_are_not_distinct_identities():
    ev = HistoryEvidence(11, 21)
    ev.observe(TOOL, {'query': NAME, 'limit': 5}, result(A, A))
    assert ev.artist_ids[KEY] == A


def test_narrow_search_still_rejected():
    ev = HistoryEvidence(11, 21)
    out = ev.observe(TOOL, {'query': NAME, 'limit': 1}, result(A))
    assert not ev.artist_ids
    assert out['data']['history_artist_identity']['status'] == 'insufficient_search_limit'


def entry(tool, args, data):
    return {'tool': tool, 'arguments': args, 'result': ok(tool, data)}


def feed():
    return entry('wikipedia_music_on_this_day', {}, {'month': 11, 'day': 21, 'matches': [
        {'type': 'births', 'year': 1900, 'article': {'title': NAME}}]})


def test_diagnostics_preserves_independent_identity_with_effective_limit():
    args = {'query': NAME, 'limit': 1}
    out = execute_history_artist_search(lambda *_: result(A), args)
    log = [feed(), {'tool': TOOL, 'arguments': args, 'result': out}]
    report = history_report(11, 21, log)
    assert 'limit=5' in report
    assert 'Artist identity: PASS' in report
    assert 'not a proof of global uniqueness' in report
    assert 'Matched pairs: 0; verified dates: 0' in report


def test_diagnostics_distinguishes_failed_date_from_verified_credit():
    record = {'mbid': R, 'title': 'Fixture recording', 'artist': NAME, 'artist_mbids': [A]}
    log = [feed(), entry('wikipedia_summary', {'title': NAME}, {
        'title': NAME, 'source_url': URL, 'result': {'title': NAME,
            'summary': f'{NAME} Jr. (November 21, 1900 – January 2, 1970) was a pianist.'}}),
        {'tool': TOOL, 'arguments': {'query': NAME, 'limit': 5}, 'result': result(A)},
        entry('musicbrainz_get_artist_recordings', {'artist_mbid': A, 'limit': 1}, {'recordings': [record]}),
        entry('musicbrainz_lookup_recording', {'mbid': R}, record)]
    report = history_report(11, 21, log)
    assert 'date pattern did not match' in report
    assert 'Recording association: PASS' in report
    assert 'Matched pairs: 0; verified dates: 0' in report


@pytest.mark.parametrize('text,expected', [
    ('Example Musician (November 22, 1900 – January 2, 1970) was a pianist.', False),
    ('Example Musician was born on November 22, 1900.', False),
    ('Example Musician (unparsed lifespan) was a pianist.', True),
    ('Example Musician (November 21, 1900 – January 2, 1970) was a pianist.', True),
])
def test_only_missing_or_consistent_date_allows_structured_resolution(text, expected):
    ev = HistoryEvidence(11, 21)
    row = feed()
    ev.observe(row['tool'], row['arguments'], row['result'])
    ev.observe('wikipedia_summary', {'title': NAME}, ok('wikipedia_summary', {
        'title': NAME, 'source_url': URL, 'result': {'title': NAME, 'summary': text}}))
    assert ev.can_resolve_structured(NAME) is expected


class ThreeBadCandidates(Fixture):
    bad = ('Fixture rejected A', 'Fixture rejected B', 'Fixture rejected C')

    def response(self, name, args):
        if name == 'wikipedia_music_on_this_day':
            out = super().response(name, args)
            out['data']['matches'][:0] = [
                {'type': 'deaths', 'year': 2018, 'article': {'title': title, 'summary': 'jazz musician'}}
                for title in self.bad]
            return out
        if name == 'wikipedia_summary' and args['title'] in self.bad:
            self.calls.append((name, dict(args)))
            title = args['title']
            return ok(name, {'title': title, 'source_url': 'https://en.wikipedia.org/wiki/' + title.replace(' ', '_'),
                             'result': {'title': title, 'summary': f'{title} (January 1, 1900 – January 24, 2018) was a jazz musician.'}})
        return super().response(name, args)


def test_three_contradictory_candidates_then_valid_artist_composite():
    provider = ThreeBadCandidates(1)
    ev = HistoryEvidence(1, 23, genre='jazz')
    flow = HistoryWorkflow(ev, provider.prompt)
    comp = HistoryComposites(flow, max_steps=25, max_tool_calls=35)
    schemas = [{'name': n} for n in TOOLS | {'final_answer'} if n != 'verify_recordings']
    def execute_one(name, args, *, expected_artist=None):
        assert flow._allowed(name, args, flow._options())
        args = flow.effective(name, args)
        raw = provider.response(name, args)
        raw['effective_arguments'] = args
        if expected_artist is not None:
            raw['history_expected_artist'] = expected_artist
        return flow.observe(name, args, ev.observe(name, args, raw))
    for _ in range(25):
        response = comp.chat(lambda *_a, **_k: {}, [], schemas)
        fn = response['message']['tool_calls'][0]['function']
        if fn['name'] == 'final_answer':
            assert fn['arguments']['status'] == 'answered'
            assert 'Hugh Masekela' in fn['arguments']['answer']
            break
        comp.execute(fn['name'], fn['arguments'], execute_one)
    else:
        pytest.fail('No final answer')
    assert [a['title'] for n, a in provider.calls if n == 'wikipedia_summary'] == [*provider.bad, 'Hugh Masekela']
    assert len(provider.calls) == comp.primitive_calls == 8
    assert not any(a.get('query') in provider.bad for n, a in provider.calls)
