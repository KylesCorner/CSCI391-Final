# Milestone 0I-D.3 — Historical anniversary and playlist expansion

## Motivation

The original On This Day adapter sorted a merged feed of events, births and deaths by descending year before truncating. This could discard birth anniversaries. The history controller stopped investigating a matched artist after one recording, and its unspecified playlist target was one (or three for personalized requests).

This increment separates event verification from track selection and supports living artists' explicit `(born ...)` biography leads as well as conventional lifespans. No regular expressions are imported by the ten replacement production modules. The narrow calendar-request recognizer uses token/string/date operations; the general domain router and other legacy modules are unchanged.

## Behavior

- The ten-entry Wikipedia discovery cap remains. If the cap would truncate a mixed feed, birth and death entries alternate, newest within each category, before general events. The feed remains discovery evidence, not verified dates.
- Explicit birth-only or death-only requests restrict candidate event types. General On This Day playlists include both categories. A selection containing at least two tracks represents both kinds when verified matches for both are available.
- Explicit musician-birth/death questions use the existing historical controller with Wikipedia biography date and musician-role evidence, without catalog lookups. The default target is five events, and the bounded search is not exhaustive.
- A playlist without an explicit track count targets ten tracks. Explicit counts are bounded to 1–25. Non-playlist requests retain the original single-match default, or three for personalized event/recording requests, and one recording per event.
- Large playlists initially try up to two verified recordings per artist. Unused catalog IDs remain eligible for additional lookups if there are insufficient artists. Track MBIDs are deduplicated; preference tiers and artist diversity determine the order. Both biography verification and independently verified artist credits remain mandatory. Recording release dates are not inferred from birth/death dates.
- Composite children use individual recording lookups, charged against the primitive tool-call budget. For playlist requests without composites, batch verification accepts at most one ID per action. No global limits are silently increased. The existing plan investigation-stage cap remains 30; even larger CLI budgets do not remove that independent cap. Partial answers remain possible, especially with provider failures or personalization reads.
- `build` requests generate drafts. A narrowly recognized affirmative `create` or `save` request reserves one step and one call from the configured budgets for a separate write stage. Research remains read-only. After normal research termination, the controller proposes exactly the selected MBIDs to the existing approval hook. No approval means no remote write. Offline mode and existing session playlist restrictions remain enforced. The title is generated from the date and a digest of the ordered IDs, allowing the existing creation ledger to reuse known successes and block uncertain replays. Complex or named creation requests are not automatically saved by this specialized controller. No automatic retries or remote readback are introduced. A confirmed write reports submitted count, not independently confirmed current remote contents.
- The legacy optional generative validator assumes historical event/recording pairs. Standalone biography answers instead use the deterministic date/role gate; the validator is explicitly skipped for that mode. Playlist drafts retain the existing optional validator. The write stage is separately logged with exact selected arguments in the execution log, not treated as an LLM-selected action.

## Verification

Targeted local tests: 67 passed, using fixture providers, the actual ReAct loop, the existing registry and MusicTools creation ledger, plus the historical composite regressions. The old small three-event fixture explicitly states its original target, rather than implicitly relying on the old default playlist size. The evaluation request file and frozen baseline results are unchanged. The complete repository and live MCP/ListenBrainz services were unavailable locally; full suite and live acceptance must be run in the user's checkout.

```bash
uv run pytest -q tests/test_historical_expansion.py tests/test_history_composites.py
uv run pytest -q
```

### Live read-only acceptance

```bash
uv run python src/code/agent.py --local-only --debug 'Which musicians were born on this day?'
uv run python src/code/agent.py --local-only --debug 'Which musicians died on this day?'
uv run python src/code/agent.py --local-only --debug 'Which musicians were born or died on this day?'
uv run python src/code/agent.py --local-only --debug --max-steps 40 --max-tool-calls 64 'Build a 10-track On This Day playlist featuring musicians born or died today. Do not save it.'
uv run python src/code/agent.py --local-only --debug --max-steps 40 --max-tool-calls 64 'Build a 10-track On This Day playlist based on my ListenBrainz tastes. Do not save it.'
```

For each playlist, verify distinct recording MBIDs, exact credits, matching calendar dates, explicit preference evidence where claimed, and a truthful shortfall if fewer than ten tracks were available. Compare debug diagnostics with the reported selection. The default 12 steps / 16 calls may not suffice for ten independently verified tracks.

### Explicit save acceptance

Only after the draft passes, run:

```bash
uv run python src/code/agent.py --local-only --debug --max-steps 40 --max-tool-calls 64 'Create a 10-track On This Day playlist based on my ListenBrainz tastes.'
```

Inspect the exact approval payload. Decline if it is not the desired selection. After approving, inspect the remote playlist to confirm its contents; the creation response alone is not a readback. Never retry an uncertain write without checking remote state.

## Known limits and evaluation comparability

Wikipedia's feed and biography lead grammar are not exhaustive. Unusual aliases, disambiguated titles, unusual date formats, missing biographies, and ambiguous catalog artist identities can still be withheld. Explicit jazz association is supported by conservative biography-role checks, not broad genre classification. A playlist with an unspecified size now has a harder ten-track target than the old one/three-track default. Record this change when comparing single-agent v2 with the frozen baseline; do not silently modify baseline grades or historical request text.
