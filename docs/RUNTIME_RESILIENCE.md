# Milestone 0G — Runtime resilience and fault handling

## Scope and defaults

Direct HTTP read recovery is enabled by default for MusicBrainz, ListenBrainz and the Wikipedia On This Day feed. `--disable retries` selects one direct HTTP attempt and disables the additional artist-browse fallback. It does not disable the existing MusicBrainz rate limiter, an outstanding Retry-After cooldown, human approval, the historical controller or the existing Wikipedia MCP retry policy. Existing Wikipedia MCP calls already retry one transient protocol/connection failure in a fresh process; this change does not stack another retry loop around them. Ollama and OpenAI inference are not retried by this policy.

`provider_retry.py` uses the existing `ToolFailure`/`ToolResult` contract. HTTP 408/429/500/502/503/504 and transient HTTPX timeouts/network/remote protocol errors are eligible. Authentication errors, missing resources, invalid requests, malformed JSON and unexpected top-level JSON shape do not retry. Success includes HTTP 204 and permitted list-valued ListenBrainz endpoints. Endpoint-specific semantic response validation remains with the provider method.

### Bounds

- Up to three attempts per direct HTTP read (one initial attempt plus two retries).
- Exponential delay `1 s`, `2 s` plus independent uniform jitter in `[0, 0.25]` seconds.
- Honor `Retry-After` in seconds or HTTP-date form by waiting at least that long. If the resulting cumulative sleep would exceed ten seconds, stop rather than retry earlier than requested.
- Unslept Retry-After values at exhaustion or wait-budget failure create a per-client, per-provider monotonic cooldown. Subsequent direct reads during the cooldown return a typed transient error without sending a request. This is not a cross-process limiter.
- The ten-second budget covers intentional backoff sleeps, not network I/O, connection setup, provider rate-limit waits, pagination or the additional bounded fallback. The original HTTP timeouts and ReAct tool/step budgets still apply; the policy is not a global wall-clock deadline.
- MusicBrainz's existing process-wide request spacing applies on every physical attempt.

### Writes

ListenBrainz POST remains single-attempt. When a tool returns `error_details.outcome_unknown=true`, the executor stops the turn with `answered_low_confidence`, blocks subsequent calls in the same batch, and instructs the operator to inspect remote state before retrying. No second mutation is dispatched automatically and deep synthesis is skipped. The playlist creation reservation ledger and approval gates remain unchanged. This applies to failures identified as uncertain by the existing transport; it does not guarantee remote exactly-once execution or resolve unknown outcomes across processes.

## Executor schema recovery

`final_answer` still requires `status`, `answer`, `confidence`, and `sources`. Since termination status is executor-owned, a call missing *only* `status` receives an executor default of `answered`, and then undergoes the same validation as a complete call. Low model confidence and earlier substantive errors still lower status. Other schema defects are logged and require a corrected call; once corrected, the isolated final-answer formatting error is not permanently sticky. Plain text after an unresolved final schema error remains low confidence. Invalid multi-call finalization and other execution failures remain conservative. All five RunStatus values are preserved.

## Artist-constrained fallback

The artist-specific MusicBrainz query uses `arid:<artist MBID>`. If its first indexed page exhausts transient recovery (other than HTTP 429, or an outstanding Retry-After), try one bounded browse page (`recording?artist=<same MBID>&inc=artist-credits`) using the same read retry policy. The original exact artist-credit, distinct MBID and distinct title checks apply. No fallback to a bare recording-title search is performed. No additional browse occurs when retries are disabled.

`ArtistFallbackGuard` handles the model-level failure seen with Artie Shaw. For simple explicit requests of the form `Find five recordings by <artist> ...`, after the artist-catalog tool fails, block an unconstrained recording-title search and repeated failed artist catalog call. A subsequent alternative retrieval must keep the resolved artist identity and have matching recording credits. Verification is limited to eligible current-turn candidates. If no such results exist, the agent withholds the unsupported answer rather than presenting namesake songs. This conservative English intent heuristic is not a general artist-identity resolver, does not replace the validator, and is not applied to the historical workflow. Genre/instrumental classification remains a separate issue.

## Deterministic fault injection

Only scripted offline mode accepts `--fault`. Offline fixtures still isolate account identity and local memory and deny all account mutations. A fault affects the first eligible fixture read or final-answer call in a runtime; a non-matching prompt may not trigger it. All music data in these cases are synthetic. A `MockTransport` runs the actual direct HTTP retry policy against a synthetic fixture response. Delays are recorded rather than slept, and jitter is zero for reproducibility. The scripted model is not an LLM benchmark and Wikipedia fixture injection does not simulate MCP transport itself.

Use the exact supported catalog fixture prompt:

```bash
uv run python src/code/agent.py --mode offline --fault http-429 --debug \
    'Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID.'
```

Ablation:

```bash
uv run python src/code/agent.py --mode offline --fault http-429 --disable retries --debug \
    'Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID.'
```

| Fault | Behavior |
|---|---|
| `http-429` | First eligible fixture read returns 429 with Retry-After 2 seconds, then succeeds. |
| `http-503` | First attempt returns 503, then succeeds. |
| `timeout` | First attempt raises a synthetic HTTPX read timeout, then succeeds. |
| `malformed-response` | First response contains invalid JSON; terminal read failure. |
| `provider-unavailable` | Every attempt of the injected logical read returns 503; bounded exhaustion. |
| `invalid-tool-arguments` | Remove only `status` from first complete final_answer call; deterministic executor repair. |
| `uncertain-write` (benchmark/test only) | MockTransport simulates a timed-out POST. The real write transport and executor must dispatch just one POST and stop. No CLI fault enables writes in offline mode. |

## Evaluation

```bash
uv run pytest -q tests/test_resilience.py
uv run pytest -q
mkdir -p evals
uv run python scripts/evaluate_resilience.py > evals/resilience_results.json
```

The controlled benchmark directly exercises `read_json`, `ReActLoop`, the scripted fixture model and a small fixture recording-verification dispatcher. Its uncertain-write case exercises the real `BrainzTools.listenbrainz_post` method using only MockTransport. It is intentionally independent of embeddings, the full agent, remote API availability and commercial inference. Do not report simulated wait as observed wall time. Run the end-to-end offline CLI and live catalog smoke separately.

```bash
uv run python src/code/agent.py --local-only --debug \
    'Find five recordings by Artie Shaw with their verified recording MBIDs.'
```

Do not intentionally cause a live rate-limit failure. If the live query succeeds without a retry, it is a compatibility smoke test, not proof of fault recovery. Inspect actual credited artist IDs before claiming live relevance.

### Trace events

- `provider_attempt`: provider, read attempt, status, HTTP status code and error category.
- `provider_retry`: reason, attempt, next attempt, maximum attempts and delay.
- `provider_recovery`: recovered, exhausted, not_retryable, wait_budget_exceeded or cooldown.
- `catalog_fallback`, `catalog_fallback_guard`: bounded alternate retrieval and blocked unsafe actions.
- `final_schema_error`, `final_schema_recovery`: isolated schema defect or corrected terminal call.
- `write_outcome_unknown`: mutation was not replayed.
- `fault_config`, `fault_injected`, `fault_not_triggered`: synthetic fault observability.

Provider retry traces contain no request URLs, headers, tokens or response bodies. Other pre-existing traces retain their existing scrubbing behavior.

```bash
jq -c 'select(.event | test("^(provider_|catalog_fallback|final_schema|write_outcome_unknown|fault_)"))' \
    "$(ls -t traces/*.jsonl | head -n 1)"
```

Full checkout regression, live smoke, and final comparative evaluation remain acceptance steps. Durable checkpoint cleanup is deferred until the multi-agent checkpoint schema is implemented.
