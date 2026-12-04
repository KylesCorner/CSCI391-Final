"""Reproduce the Wikipedia/MusicBrainz path without the LLM.

Use --raw-wikipedia to inspect actual public feed and MCP response data.
The standalone diagnostic is not an agentic evaluation run.
"""
from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path

from history_evidence import HistoryEvidence, normalize, _valid_mbid
from history_diagnostics import history_report


def run(month, day, wiki, brainz, *, artists=(), limit=10, max_candidates=2,
        artist_limit=5, recording_limit=1, raw_wikipedia=False, genre=None):
    evidence = HistoryEvidence(month, day, genre=genre)
    log = []

    def call(provider, name, args):
        raw = provider.execute_tool(name, args)
        result = evidence.observe(name, args, raw)
        log.append({'tool': name, 'arguments': args, 'result': result})
        print(f'{name}: {args}', flush=True)
        if not result.get('ok'):
            print(f"  ERROR: {result.get('error', 'unknown error')}")
        if raw_wikipedia and name.startswith('wikipedia_'):
            print('--- PUBLIC PROVIDER RESPONSE (untrusted data) ---')
            print(json.dumps(raw, indent=2, ensure_ascii=False))
        return result.get('data', {}) if result.get('ok') else {}

    call(wiki, 'wikipedia_music_on_this_day', {'month': month, 'day': day, 'limit': limit})
    candidates = sorted(dict.fromkeys(evidence.candidates.values()), key=lambda title: not evidence.genre_hint(title))
    if artists:
        desired = {normalize(title) for title in artists}
        for title in artists:
            if normalize(title) not in {normalize(c) for c in candidates}:
                print(f'WARNING: {title} not found among accepted feed candidates (limit={limit}).')
        candidates = [title for title in candidates if normalize(title) in desired]
    for title in candidates[:max_candidates]:
        call(wiki, 'wikipedia_summary', {'title': title})
        # Deliberately inspect catalog evidence even if the date failed, to isolate both failures.
        call(brainz, 'musicbrainz_search_artists', {'query': title, 'limit': artist_limit})
        resolved = evidence.artist_ids.get(normalize(title))
        if not resolved:
            continue
        data = call(brainz, 'musicbrainz_get_artist_recordings', {'artist_mbid': resolved, 'limit': recording_limit})
        for row in data.get('recordings', [])[:recording_limit]:
            if _valid_mbid(row.get('mbid')):
                call(brainz, 'musicbrainz_lookup_recording', {'mbid': row['mbid']})
    print('\n' + history_report(month, day, log, genre=genre))
    return log


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('month', type=int)
    parser.add_argument('day', type=int)
    parser.add_argument('--artist', action='append', default=[], help='Restrict to a named feed candidate; repeat for multiple artists')
    parser.add_argument('--limit', type=int, choices=range(1, 11), default=10, help='Feed candidate limit')
    parser.add_argument('--max-candidates', type=int, choices=range(1, 11), default=2)
    parser.add_argument('--artist-limit', type=int, choices=range(1, 11), default=5, help='Use 5 or more for verification; smaller limits are diagnostic only')
    parser.add_argument('--recording-limit', type=int, choices=range(1, 11), default=1)
    parser.add_argument('--genre', choices=['jazz'], help='Require independent jazz biography evidence')
    parser.add_argument('--raw-wikipedia', action='store_true', help='Print public Wikipedia tool responses')
    args = parser.parse_args()
    try:
        date(2024, args.month, args.day)
    except ValueError as exc:
        parser.error(str(exc))
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / '.env')
    from brainz import BrainzTools
    from wikipedia_tools import WikipediaTools
    with WikipediaTools() as wiki, BrainzTools() as brainz:
        run(args.month, args.day, wiki, brainz, artists=args.artist, limit=args.limit,
            max_candidates=args.max_candidates, artist_limit=args.artist_limit,
            recording_limit=args.recording_limit, raw_wikipedia=args.raw_wikipedia, genre=args.genre)


if __name__ == '__main__':
    main()
