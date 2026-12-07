# Milestone 0I-C — Discovery and research integration

## Scope

This increment addresses the observed H08 artist-relationship and H09 personalized fresh-release failures, and strengthens the existing collaborative-filtering recommendation adapter. It builds on 0I-A and 0I-B plus the no-regex regression fix. It introduces no regular expressions, no new persistence, no remote mutations, no new dependencies, and no changes to the frozen evaluation rubric or procedural prompts. Existing unrelated legacy regular expressions are outside this increment.

## Provider contracts

### Artist relationships

`musicbrainz_get_artist_relationships(artist_mbid, limit=10)` performs `GET /ws/2/artist/{mbid}?inc=artist-rels&fmt=json`. The supplied MBID must be resolved first. The returned identity must match it. The adapter filters to artist targets before applying the 1–25 row limit; it reports the total number of returned relationship rows and whether they were truncated. Each row has an artist MBID, name, relationship type, direction, begin/end dates and attributes. Direct relations are not necessarily evidence of a shared recording. Membership, family, and other connections must be labeled as such. No relationship returned is not evidence that no collaboration occurred. Existing generic artist lookup remains compatible.

### Fresh releases

`get_fresh_releases(username=None, days=14, limit=5, release_date=None, scope="personal", past=True, future=True)` retains its original registered tool name and now defaults to the configured account (`LISTENBRAINZ_USER`). A named account is respected. Sitewide reads require `scope="sitewide"`; the optional pivot date is accepted only for sitewide reads. No fallback to sitewide on a failed personal request. `days` is bounded to 1–90 and `limit` to 1–25. At least one of `past`/`future` must be true. Both the array and explicit payload/release array forms are accepted; arbitrary empty objects or malformed metadata are not accepted as successful empty results. HTTP 204 is unavailable, not a certified empty result. Rows are deduplicated by release MBID, dates are compared with the local calendar pivot, and a source URL is provided. Provider-selected personal releases do not establish a complete history of listening or actual streaming availability. An upcoming date is not a released album. Unknown dates are preserved as unknown; malformed non-null dates fail closed. The selection and past/future filters are provider-defined.

### Recommendations

`listenbrainz_recommend_recordings(username=None, count=5, artist_type=None)` retrieves provider-ranked recording candidate MBIDs, validates the response identity/entity/IDs and scores, deduplicates by recording MBID, and returns at most 25 candidates. No forced recommendation type is sent by default; explicit legacy types are accepted only when confirmed in the returned payload. HTTP 204 means recommendations are not generated, distinct from a valid empty list. Provider scores are not probabilities. This operation does not verify recording metadata. The agent should call existing `verify_recordings` before claiming verified titles and artists. A separately labeled taste-based fallback may use `listenbrainz_top_artists` for the same account, followed by verified artist catalog reads. This fallback is agent-selected through schema guidance, not an automatic guarantee. Sitewide statistics are not personalized evidence.

### Routing

The existing model classifier receives descriptions/examples for discovery and direct artist relations. Ordinary token comparisons add read-domain schemas for explicit release, relationship, or personalized recommendation terminology. These operations only expose tools; the agent still selects actions and renders answers. No answer templates or request-ID dispatch. The legacy On This Day route remains unchanged.

## Local verification

The changed `music_tools.py` was reconstructed from the current GitHub blob and verified against the original SHA `ae9efd589d665f2952b957cb573b2a9abf49012e` before modification. Other replacements build on the 0I-B/no-regex artifacts. The local isolated checkout has the relevant provider modules and GitHub-verified `execution.py` and `tracing.py` support modules, but not the complete repository.

```
pytest -q tests/test_discovery_integration.py tests/test_brainz_smoke.py -k 'not discovery_router'
```

Observed: **52 passed, 5 skipped, 3 deselected**. The three deselected router tests require the original historical-evidence dependencies. All delivered Python modules compile. The full suite and live acceptance remain to be performed in the user's checkout. Existing legacy regex usage is not removed; AST tests cover the four changed production modules. No test uses real credentials or network traffic unless existing opt-in live tests are explicitly enabled.

## Acceptance

Run from the repository root after extracting complete files:

```
uv run pytest -q tests/test_discovery_integration.py tests/test_brainz_smoke.py
uv run pytest -q
uv run python src/code/agent.py --local-only --debug "What other artists collaborated with Charlie Christian? Check MusicBrainz artist relationships."
uv run python src/code/agent.py --local-only --debug "Are there new releases from artists in my ListenBrainz listening history?"
uv run python src/code/agent.py --local-only --debug "Recommend five recordings based on my ListenBrainz listening tastes. Verify the recording MBIDs. Do not create a playlist."
```

Inspect actual evidence, not merely status. H08 must resolve the correct artist then use relationship evidence (do not infer individual co-performers from shared group membership). H09 must call the user-specific fresh-releases endpoint and distinguish recent/upcoming/empty/unavailable results. Recommendations must have verified identities or honest limitations; if the CF provider lacks data, any fallback must be grounded in actual account data. No account writes. Re-run the B03/B10 seven-day exclusion requests during 0I-D. Final-answer constraint enforcement and sticky confidence recovery are not implemented in 0I-C. Update mechanical tool aliases in the corrective evaluation harness at 0I-E (e.g., lifetime count, current playback, seven-day check, dedicated relationship lookup); preserve the frozen baseline and original request definitions. Since this increment responds to known benchmark failures, the corrective benchmark measures regression repair rather than independent held-out generalization.

## References

- https://musicbrainz.org/doc/MusicBrainz_API (relationship includes)
- https://listenbrainz.readthedocs.io/en/latest/users/api/misc.html (fresh releases)
- https://listenbrainz.readthedocs.io/en/latest/users/api/recommendation.html (collaborative-filtering recommendations)
