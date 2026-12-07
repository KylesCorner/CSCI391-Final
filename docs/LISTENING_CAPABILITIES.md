# Milestone 0I-A — Listening capability restoration

## Motivation and scope

The frozen single-agent v1 evaluation recorded 30 correct of 40 functional and variance executions (75%). The H02 total-listen-count request failed in all three runs, H01 recent listens failed, and B01 current playback was answered without provider evidence. A subsequent standalone test reproduced invalid `count=100` requests and a request to the literal `LISTENBRAINZ_USER` account. These observations motivate a capability repair, not a new agent or more generous inference budget.

This increment implements the P0 listening reads and input diagnostics. It does not claim to correct all 0I failures. The original evaluation artifacts and baseline Git tag must remain unchanged.

## Implementation

- `listenbrainz_get_listen_count(username=None)` reads `GET /1/user/{username}/listen-count`; the count must be a nonnegative JSON integer, including zero. A page of recent listens is never used to estimate a lifetime count.
- `listenbrainz_get_playing_now(username=None)` reads `GET /1/user/{username}/playing-now`; it requires a coherent playback response with zero or one track. An empty result means that ListenBrainz reports no current playback, not that the user is definitely not listening to music. Contradictory or malformed responses fail safely.
- `listenbrainz_recent_listens` retains the 1–25 result bound, provider order and duplicate listens; malformed data is not interpreted as empty history.
- For these reads, top artists and recording recommendations, omitted `username` resolves from `LISTENBRAINZ_USER`. The previously observed literal `LISTENBRAINZ_USER` is accepted as a reserved own-account sentinel. Explicit third-party account names remain explicit. Missing configuration fails before transport; username path traversal and credential-bearing usernames are rejected.
- The existing account-read controller handles unambiguous standalone own-account lifetime count, current playback, and explicitly bounded recent-listen requests. Recent counts may be written as digits 1–25 or as words one through ten. Compound requests, explicitly named third-party accounts, time-filtered counts and unsupported phrasings remain on the general agent path. Only providers implementing the relevant concrete read method qualify for the deterministic online path.
- The controller supplies one logical read followed by deterministic `final_answer` through the existing ReAct loop. HTTP retry policy, step and tool-call budgets, and read-only approval rules remain in effect. A successful read requires no inference call for routing, final synthesis, or generative validation. Account-state reads are not indexed as episodic facts.
- Both new tools are registered as read-only listening-domain tools, and are excluded from the within-turn cache. Offline providers have synthetic responses with isolated identity; the scripted offline prompt set is unchanged.
- Schema errors identify declared fields and constraints instead of echoing rejected argument values. In particular, `count=100` yields an actionable 1–25 bound error. Invalid arguments still do not execute a request. The previous global sticky-confidence behavior for other model-driven turns is unchanged.

API references:

- https://listenbrainz.readthedocs.io/en/latest/users/api/core.html
- https://listenbrainz.readthedocs.io/en/latest/users/json.html

## Verification

Run from the repository root:

```bash
uv run pytest -q tests/test_listening_capabilities.py tests/test_brainz_smoke.py
uv run pytest -q
```

The delivered targeted tests were executed using the changed modules, the original ReAct executor, provider retry module, and verified copies of the required execution/result/tracing dependencies. Results: 57 passed, 5 skipped (live smoke tests). This is not a full-repository regression run or evidence of a live ListenBrainz account read. The test for schema count was updated from 10 to 12 registered Brainz tools; no original test was disabled.

Live acceptance (requires the existing `.env` and network):

```bash
uv run python src/code/agent.py --local-only --debug 'How many total listens do I have?'
uv run python src/code/agent.py --local-only --debug 'What are my 10 most recent listens?'
uv run python src/code/agent.py --local-only --debug 'What am I listening to right now?'
uv run python src/code/agent.py --local-only --debug 'Show me my five most recent listens on ListenBrainz.'
```

Expected success: one relevant provider tool, one final answer, two ReAct steps, status `answered`, high confidence, no commercial inference. Current playback may legitimately be absent. If a provider returns an error, low confidence is appropriate; do not grade an unsupported answer correct. Confirm total counts and current playback against the direct provider response or account UI. Record the run date and actual live output; do not assume the fixture pass rate translates to live accuracy.

## Outstanding 0I work

1. Live acceptance and full-repository regression; validate original baseline provenance and preserve the existing evaluation directory.
2. Investigate top-artist time ranges and HTTP 400, and collect sanitized response diagnostics for the earlier JSON decoding failures. This increment does not identify the underlying response failure cause.
3. Complete bounded seven-day listen exclusion, fresh-release routing, personalized discovery fallback and artist relationship retrieval.
4. Refine recovery confidence only when corrected evidence actually fulfills the request; retain conservative behavior on unresolved errors and uncertain writes.
5. Rerun the original functional and variance evaluation in a new output directory once all 0I corrections are complete; grade independently and record a distinct single-agent v2 revision. Do not overwrite v1, change prior grades, or attribute these capability repairs to multi-agent orchestration.
