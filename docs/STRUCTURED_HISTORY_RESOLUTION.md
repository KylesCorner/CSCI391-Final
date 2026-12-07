# 0I-D.4 — Structured historical evidence resolution

## Scope and provenance

The December 7 live diagnostics showed that the Wikipedia feed returned births and deaths, but several biography dates failed to verify. Other candidates failed exact-name resolution, or had no direct recording credits. The logs did not include raw biography responses or MusicBrainz search payloads. The new regression fixtures therefore reproduce the observed failure classes, not the actual remote response bytes. No artist-specific exceptions are used in production code.

## Evidence and execution

- Artist search preserves `life_span` and up to ten typed aliases per returned candidate. The historical controller requires a matching canonical name or explicit artist/legal-name alias, a unique positive structured match within the returned results, an exact complete anniversary date for a `Person`, and an already retrieved, source-bound Wikipedia article. The old exact-name route remains for a unique date-verified biography when structured metadata is absent; structured conflicts veto that route. Partial dates and search-hint aliases cannot establish an identity. A recognized conflicting subject date blocks structured recovery. The catalog search does not prove global uniqueness.
- Standalone birth/death results additionally require positive source-bound musical role evidence, from a biography lead or the same Wikipedia article's short description. A feed announcement or the MusicBrainz `Person` type alone cannot establish a musical role. The article extract may supplement the MCP summary when the URL matches the candidate. The feed extract and summary are both Wikipedia, not independent sources. The structured fallback cites MusicBrainz explicitly.
- The calendar feed still returns the requested primary `matches` limit, plus up to ten reserve biographical candidates. The reserve is from the same feed read and supplies no automatic date or role certification. Existing step and tool budgets remain unchanged.
- A historical playlist with a resolved `Person` and an empty successful direct catalog may request `musicbrainz_get_artist_recordings(artist_mbid=..., associated_bands=True)`. This is a separate bounded tool action, not an automatic silent conversion of a direct catalog query. It uses one relationship lookup and examines at most two related group catalogs; internal paging and transport retries are governed by the existing adapter limits. The global budget counts tool operations, not raw HTTP requests. The relationship must be a forward `member of band` edge for the resolved artist. A separate recording lookup must confirm the band's credit, and the recording must have been discovered in that band's catalog. Rendered answers distinguish documented band association from personal performance evidence. Membership dates and individual recording participation are not certified. Other requests retain direct artist credits; the historical playlist fallback is intended for related historical music, not a claim of personal performance. No write logic was changed.
- For singleton structured-recovery and band-catalog actions the controller chooses the eligible action without another model inference. Other model-selected discovery and the existing plan gates remain in place. The expanded investigation may still exhaust the configured plan/read budget. No budget defaults or benchmark prompts changed.
- `history_report` now explains structured-date sources, identity status and band associations. A prose-date mismatch can coexist with a successful structured lifespan check; this is intentional.

## Provider references

- https://musicbrainz.org/doc/MusicBrainz_API/Search/ArtistSearch
- https://musicbrainz.org/doc/MusicBrainz_API/Examples
- https://musicbrainz.org/doc/Aliases
- https://musicbrainz.org/relationship/5be4c609-9afa-4ea0-910b-12ffb71e3821

## Regression and live acceptance

Run `uv run pytest -q tests/test_structured_history_resolution.py tests/test_historical_expansion.py tests/test_history_composites.py tests/test_history_nickname_dates.py tests/test_brainz_smoke.py` then the entire `uv run pytest -q` suite.

Use fixed December 7 requests for reproducibility:

```
uv run python src/code/agent.py --local-only --debug --max-steps 40 --max-tool-calls 64 "Which musicians were born or died on December 7?"
uv run python src/code/agent.py --local-only --debug --max-steps 40 --max-tool-calls 64 "Build a 10-track On This Day playlist for December 7. Do not save it."
```

Check each structured date and each band association in the diagnostic output; partial evidence must remain partial. Actual provider and model behavior may differ from mocked tests. If live verification still fails, retain the exact sanitized provider result/biography lead for diagnosis rather than hardcoding artist-specific facts.

## Local verification

The isolated checkout passed 180 targeted tests (42 new structured-resolution cases, 138 pre-existing cases), five opt-in live tests skipped, four router cases deselected. Python compilation succeeded. The complete repository and live providers were not available for verification. No GitHub changes, patches, or installation scripts are included.
