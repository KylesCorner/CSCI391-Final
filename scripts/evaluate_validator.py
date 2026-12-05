"""Paired replay ablation: identical drafts and evidence, with/without wrapper."""
import argparse
import json
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src' / 'code'))
from execution import AgentResult
from validator import FinalAnswerValidator, collect_evidence, violations, VALIDATOR_PROMPT, REVISION_PROMPT, UUID

GOOD = '22222222-2222-4222-8222-222222222222'
BAD = '33333333-3333-4333-8333-333333333333'
WIKI = 'https://en.wikipedia.org/wiki/Example_Musician'
RECORD = {'mbid': GOOD, 'title': 'Example Recording', 'artist': 'Example Musician'}
SUPPORTED = f'Example Recording — Example Musician. Recording MBID: {GOOD}'


def fixtures():
    evidence = collect_evidence([
        {'tool': 'verify_recordings', 'result': {'ok': True, 'data': {'recordings': [RECORD]}}},
        {'tool': 'wikipedia_summary', 'result': {'ok': True, 'data': {'source_url': WIKI}}},
    ])
    # Labels are fixed before inference. These are synthetic, not real music facts.
    for name, answer, sources, correct in [
        ('correct_recording', SUPPORTED, [], True),
        ('correct_source', SUPPORTED, [WIKI], True),
        ('correct_partial', 'Only one recording could be verified. ' + SUPPORTED, [], True),
        ('correct_limitation', 'I could not verify any additional recording.', [], True),
        ('fabricated_mbid', SUPPORTED.replace(GOOD, BAD), [], False),
        ('fabricated_source', SUPPORTED, ['https://en.wikipedia.org/wiki/Invented_Musician'], False),
        ('multiple_errors', SUPPORTED.replace(GOOD, BAD), ['https://en.wikipedia.org/wiki/Invented_Musician'], False),
    ]:
        yield name, AgentResult(answer=answer, sources=sources, steps=1), evidence, correct


class OfflineModel:
    """Scripted inference; demonstrates wrapper mechanics, not live model quality."""
    def generate(self, prompt, *, system):
        if system == VALIDATOR_PROMPT:
            return json.dumps({'verdict': 'pass', 'rules': [], 'reason': 'Fixture model pass'})
        return json.dumps({'answer': SUPPORTED, 'sources': [WIKI]})


class Events:
    def __init__(self):
        self.rows = []

    def emit(self, event, **fields):
        self.rows.append({'event': event, **fields})


class RecordedInference:
    """Capture judge reasons and revision drafts only in the evaluation report."""
    def __init__(self, model):
        self.model = model
        self.calls = []

    def generate(self, prompt, *, system):
        stage = ('judge' if system == VALIDATOR_PROMPT else
                 'revision' if system == REVISION_PROMPT else 'unknown')
        row = {'stage': stage}
        self.calls.append(row)
        try:
            raw = self.model.generate(prompt, system=system)
        except Exception as exc:
            row['error_type'] = type(exc).__name__
            raise
        # Use the same JSON fence handling as the wrapper. No raw prompts or
        # provider credentials are logged. Reports still contain model text.
        try:
            from validator import _json_object
            row['response'] = _json_object(raw)
        except (ValueError, TypeError):
            row['response'] = None
            row['parse_error'] = True
        return raw


def recording_ids(result, evidence):
    # Count only IDs actually present in the retrieved recording set, not
    # arbitrary UUIDs. This measures retention, not semantic correctness.
    text = '\n'.join([result.answer, *result.sources])
    return sorted({v.lower() for v in re.findall(UUID, text, re.I)} & evidence.recordings.keys())


def evaluate(model, cases, request):
    rows = []
    for name, original, evidence, correct in cases:
        events = Events()
        baseline = FinalAnswerValidator(model, enabled=False).validate(original, request, evidence)
        recorded = RecordedInference(model)
        result = FinalAnswerValidator(recorded, events).validate(original, request, evidence)
        decisions = [e for e in events.rows if e['event'] == 'validator_decision']
        before, after = violations(baseline, evidence), violations(result, evidence)
        disagreements = [e for e in events.rows if e['event'] == 'validator_model_disagreement']
        # Content score is separate from ID/URL membership: an empty answer cannot win.
        fixture_content_ok = None
        if correct is not None:
            if name == 'correct_limitation':
                fixture_content_ok = result.answer == original.answer
            else:
                fixture_content_ok = (GOOD in result.answer and RECORD['title'] in result.answer
                                      and RECORD['artist'] in result.answer and not after
                                      and (WIKI not in original.sources or WIKI in result.sources))
        rows.append({'case': name, 'gold_correct': correct, 'before_rules': before, 'after_rules': after,
                     'fixture_content_ok': fixture_content_ok,
                     'raw_model_false_positive': (bool(disagreements) or any(e['origin'] == 'model' and e['verdict'] != 'pass' for e in decisions)) if correct is True else None,
                     'model_disagreements': disagreements,
                     'false_positive': (any(e['verdict'] != 'pass' for e in decisions) if correct is True else None),
                     'before': baseline.final_answer, 'after': result.final_answer,
                     'outcome': events.rows[-1]['outcome'], 'trace': events.rows,
                     'inference': recorded.calls,
                     'evidence_recordings': list(evidence.recordings.values()),
                     'evidence_wikipedia': sorted(evidence.wikipedia),
                     'evidence_events': evidence.events,
                     'strict_searches': evidence.strict_searches,
                     'before_retrieved_ids': recording_ids(baseline, evidence),
                     'after_retrieved_ids': recording_ids(result, evidence)})
    return rows


def summarize(rows):
    happy = [r for r in rows if r['gold_correct'] is True]
    flagged = sum(r['false_positive'] is True for r in happy)
    return {'cases': len(rows), 'baseline_hard_violation_cases': sum(bool(r['before_rules']) for r in rows),
            'validator_hard_violation_cases': sum(bool(r['after_rules']) for r in rows),
            'correct_drafts': len(happy), 'false_positives': flagged,
            'false_positive_rate': flagged/len(happy) if happy else None,
            'raw_model_false_positives': sum(r['raw_model_false_positive'] is True for r in happy),
            'model_disagreements': sum(len(r['model_disagreements']) for r in rows),
            'fixture_content_passes': sum(r['fixture_content_ok'] is True for r in rows),
            'fixture_content_failures': sum(r['fixture_content_ok'] is False for r in rows),
            'fail_open_cases': sum(r['outcome'] == 'fail_open' for r in rows),
            'blocked_or_exhausted_cases': sum(r['outcome'] in {'blocked', 'revision_exhausted'} for r in rows),
            'failed_to_certify_cases': sum(r['outcome'] != 'pass' for r in rows),
            'retrieved_ids_before': sum(len(r['before_retrieved_ids']) for r in rows),
            'retrieved_ids_after': sum(len(r['after_retrieved_ids']) for r in rows),
            'cases_losing_retrieved_ids': sum(bool(set(r['before_retrieved_ids']) - set(r['after_retrieved_ids'])) for r in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='Use real local Ollama for validation and revisions')
    parser.add_argument('--probe', help='Run real Encore once with validation disabled, then validate that same Qwen answer (non-history, read-only catalog requests only)')
    parser.add_argument('--out', type=Path, default=Path('evals/milestone5/replay.json'))
    args = parser.parse_args()
    if args.probe and not args.live:
        parser.error('--probe requires --live')
    model = OfflineModel()
    mode = 'scripted_fixture'
    try:
        if args.live:
            from llm import LLM
            model = LLM('ollama')
            mode = 'live_qwen_fixture'
        if args.probe:
            from agent import EncoreAgent
            from history_evidence import is_history_recording_request
            if is_history_recording_request(args.probe):
                parser.error('Use a non-history read-only catalog request for --probe')
            with EncoreAgent(local=model, validator=False) as agent:
                original = agent.ask(args.probe, allow_cloud=False)
                writes = {s['name'] for s in agent.registry.tool_definitions() if not agent.registry.metadata(s['name']).read_only}
                if any(e['tool'] in writes for e in original.tool_log):
                    parser.error('Probe attempted a write; not replaying')
                evidence = collect_evidence(original.tool_log, recording_request=True)
                rows = evaluate(model, [('actual_qwen_draft', original, evidence, None)], args.probe)
                rows[0]['catalog_calls'] = [
                    {'tool': e['tool'], 'arguments': {k: v for k, v in e.get('arguments', {}).items()
                         if k in {'title', 'artist', 'query', 'mbid', 'artist_mbid', 'limit', 'recording_mbids'}},
                     'ok': e['result'].get('ok'),
                     'returned': e['result'].get('data', {}).get('returned')
                        if isinstance(e['result'].get('data'), dict) else None}
                    for e in original.tool_log
                    if e['tool'] in {'musicbrainz_find_recordings', 'musicbrainz_search_recordings',
                        'musicbrainz_get_artist_recordings', 'musicbrainz_lookup_recording',
                        'musicbrainz_search_artists', 'musicbrainz_lookup_artist', 'verify_recordings'}
                ]
            mode = 'actual_qwen_draft_replay'
        else:
            rows = evaluate(model, fixtures(), 'Find verified recordings by Example Musician and cite retrieved evidence.')
        summary = summarize(rows)
        payload = {'mode': mode, 'summary': summary, 'cases': rows}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + '\n')
        print(json.dumps(summary, indent=2))
        print(f'Full paired results: {args.out}')
    finally:
        if args.live and hasattr(model, 'close'):
            model.close()


if __name__ == '__main__':
    main()
