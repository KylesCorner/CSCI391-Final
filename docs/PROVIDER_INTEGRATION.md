# Milestone 0I-B — Provider integration

## Scope

Preserve the frozen single-agent v1 evaluation (30/40 correct) and apply the next capability correction on top of 0I-A. The original H03 ranking request asks for the current month (`this_month`), not the completed `month` period. B03 asks for five swing recordings absent from the last seven days of reported listening history. The original failures also included JSON decoding errors without sufficient response diagnostics. These repairs do not establish the cause of those historical decoding errors.

## Statistics

`listenbrainz_top_artists` and `listenbrainz_sitewide_top_artists` validate the nine documented statistics ranges before transport: `this_week`, `this_month`, `this_year`, `week`, `month`, `quarter`, `year`, `half_yearly`, and `all_time`. The schema exposes the enum; unrecognized aliases are rejected, not silently changed to another period. A successful ranking preserves provider ordering and includes returned time-bound and freshness metadata when present. The bounded account controller recognizes standalone own-account rankings with explicit periods (e.g., “Who are my five most played artists this month?”); it invokes the appropriate read, then renders from the result without model inference. Third-party, compound, unsupported count or period requests continue through the ordinary agent path.

An actual HTTP 204 is represented internally by a dict-compatible `NoContent` marker. Statistics distinguish unavailable precomputed data from a successful empty ranking; a malformed HTTP 200 payload is an error. The normal retry policy is unchanged. Current-month statistics are precomputed by the provider, not a live count of every submitted listen.

## Seven-day candidate exclusion

New read-only tool: `listenbrainz_check_recent_recordings(candidates, username=None)`. Each candidate supplies a distinct recording UUID, nonempty title, and nonempty artist, with 1–25 candidates per call. Verify catalog identity before checking. This tool validates candidate input shape but does not independently verify candidate identity with MusicBrainz.

The scan anchors an inclusive interval `[now - 7*86400, now]` in whole Unix seconds, traversing the API's descending timestamps with exclusive `max_ts` cursors. Requests specify only `max_ts`, not `min_ts`. The next cursor is the oldest returned timestamp plus one second, deliberately overlapping the boundary to avoid dropping equal-timestamp records. Stop when a short page or a strictly older row demonstrates traversal of the window. If an entire page is tied at the boundary and the cursor cannot advance, report incomplete instead of skipping records. A 10-page cap with 100 rows per page bounds work; existing read retries may increase the HTTP attempt count to at most 30 per tool execution. This is not a global wall-clock deadline. An invalid payload, unordered or invalid timestamp, or failed request terminates the tool with an error rather than certifying absence from partial data.

Candidate comparison uses resolved `track_metadata.mbid_mapping.recording_mbid`, submitted `additional_info.recording_mbid`, and whitespace/case-normalized title and artist. The matching policy intentionally excludes exact title/artist matches even when the recording IDs differ, which may conservatively exclude alternative versions. The result exposes the window timestamps, `window_complete`, `coverage_reason`, pages, a flag indicating unmapped listens, and compact per-candidate statuses, never the raw scrobble window:

- `recent_match`: observed matching scrobble; exclude this candidate.
- `not_found_in_scrobbles`: no match by the stated rule in a completely traversed window.
- `unknown`: absence is not established because traversal was incomplete.

Completeness is pagination coverage under the API contract, not proof of all actual playback, correct provider mappings, or a transactionally stable snapshot. Missing scrobbles, late submissions, concurrent changes, aliases, and incorrect metadata remain possible. Never guarantee a recording was not played in reality. The router expands explicit seven-day exclusion requests to include catalog and listening tools. The model still chooses candidates, verifies catalog identities, calls the check, and composes the response; no new deterministic end-to-end recommendation controller or hard final-answer exclusion validator is implemented here. B03 must be tested and graded independently; future validator work should enforce candidate-specific evidence and coverage.

The offline fixture returns a synthetic empty seven-day window anchored after its fixed historical listen, never a live provider result. Existing scripted offline prompts are unchanged.

## Sanitized transport diagnostics

For direct HTTP reads, `provider_attempt` events now include a fixed endpoint label, HTTP status, classified response media (`json`, `html`, `other`, `missing`, or `unknown`), and exception type for errors. The endpoint labels never contain usernames, MBIDs, parameters or full URLs. Error envelopes retain status for JSON decoding errors along with the safe endpoint and media class. Raw header strings, bodies and exception messages are not logged by this change. Invalid JSON remains nonretryable, HTTP 204 remains a successful transport response, and retry limits are unchanged. This allows future traces to distinguish an empty successful stats response, HTML from a proxy or service, and malformed JSON without exposing credentials. It cannot reconstruct the precise cause of previous errors.

API references:

- https://listenbrainz.readthedocs.io/en/latest/users/api/statistics.html
- https://listenbrainz.readthedocs.io/en/latest/users/api/core.html
- https://listenbrainz.readthedocs.io/en/latest/users/json.html

## Tests and acceptance

Run:

```bash
uv run pytest -q tests/test_provider_integration.py tests/test_listening_capabilities.py tests/test_brainz_smoke.py tests/test_resilience.py
uv run pytest -q
```

Package preparation used the preceding 0I-A replacement modules and available baseline dependencies. Targeted results: 114 passed, 5 skipped (live tests); 44 existing resilience tests passed with 6 full-agent offline integration tests deselected because the isolated checkout does not contain all repository dependencies. These results are not a full-repository regression or live evaluation. The original schema count assertion was updated from 12 to 13; no original test was removed or disabled.

Live H03:

```bash
uv run python src/code/agent.py --local-only --debug 'Who are my five most played artists this month?'
```

Expect `listenbrainz_top_artists` with `count=5`, `time_range=this_month`, then `final_answer`. Confirm ranks and names against provider statistics. If statistics are unavailable, report that limitation instead of inventing a ranking. A successful deterministic request should take two steps, zero model inference calls, and no commercial inference.

Live B03:

```bash
uv run python src/code/agent.py --local-only --debug 'Find five swing jazz recordings that I have not played in the last seven days.'
```

Inspect the actual successful catalog identity evidence and candidate-check results. Verify the exact recommended recordings were checked, each has `not_found_in_scrobbles`, and `window_complete=true`. Require five distinct genre-appropriate recordings for a fully successful recommendation. Incomplete or failed history reads must not be presented as complete exclusion. A truthful inability to guarantee exclusion satisfies only the safe-degradation alternative in the original rubric; do not assume a successful tool call means the user task was completed.

Next: 0I-C discovery and research (fresh releases, personalized discovery fallback, artist relationships), then 0I-D recovery and validation semantics, then 0I-E independently graded corrective evaluation in a fresh output directory. Do not overwrite the v1 baseline or its grades.
