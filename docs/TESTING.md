# Testing

This project uses `pytest` for testing and `uv` as the package manager.

## Running Tests

To run the default offline suite (including mocked integration tests):

```bash
uv run pytest -q
```

To run a specific test file:

```bash
uv run pytest -q tests/unit/test_error_diagnostics.py
```

To run only the unit-test directory:

```bash
uv run pytest -q tests/unit
```

## Integration Tests

Mocked integration tests run offline. Only **live** tests are skipped by default;
each requires its explicit `RUN_*_LIVE=1` flag. Never set these flags just to run
the ordinary suite. Configuration comes from the existing root `.env`; do not
paste its credentials into test output or reports.

### Live API Tests

The following live API tests are available:

- **OpenAI**: Requires `RUN_OPENAI_LIVE=1` and `OPENAI_API_KEY` environment variables.
  - This is a paid OpenAI API test that requires a valid API key with sufficient credits.
  - The test will fail if you don't have access to the paid API.

- **Ollama**: Requires `RUN_OLLAMA_LIVE=1` and a running Ollama instance.
  - Default model: `qwen3:8b`; configure with `OLLAMA_MODEL` and `OLLAMA_BASE_URL`.
  - This checks local generation, not music API availability.

### MusicBrainz & ListenBrainz

The following tests require setting:

- `RUN_MUSICBRAINZ_LIVE=1`
- `MUSICBRAINZ_CONTACT` (a contact email for MusicBrainz)
- For ListenBrainz:
  - `RUN_LISTENBRAINZ_LIVE=1`
  - `LISTENBRAINZ_USER` (a valid username)
  - `LISTENBRAINZ_TOKEN` (a valid API token)

The runtime music tools use `LISTENBRAINZ_USER`. The legacy recent-listens smoke
case in `tests/test_brainz_smoke.py` still checks `LISTENBRAINZ_USERNAME`; that
case needs that existing test-specific name as well. Neither name is renamed
by this diagnostics change.

### Wikipedia

The following tests require setting:

- `RUN_WIKIPEDIA_LIVE=1`
- The configured Wikipedia MCP launcher and language. No
  `WIKIPEDIA_ACCESS_TOKEN` is required by the current adapter. See
  [MCP client configuration](MCP_CLIENT.md).

### Agent Tests

The agent tests can be run with:

```bash
uv run pytest -q tests/test_agent_smoke.py
```

Most tests in this file are offline. Its live cases require:

- `RUN_AGENT_LIVE=1` to enable live testing.
- For OpenAI agent tests, set `RUN_OPENAI_AGENT_LIVE=1`.

### Router Tests

To evaluate the configured Ollama router's actual language classification:

```bash
RUN_ROUTER_LIVE=1 uv run pytest -q -s tests/test_router_live.py
```

This sends only public fixture prompts to Ollama; it does not execute tools or
contact MusicBrainz, ListenBrainz, Wikipedia or OpenAI. See
[routing evaluation](ROUTING_EVALUATION.md).

## Timeout and error regression tests

```bash
uv run pytest -q tests/unit/test_error_diagnostics.py tests/test_tool_registry.py tests/test_tracing.py
```

Fault-injected HTTP transports test connect/read/write/pool timeouts, network
failures, HTTP error categories, malformed JSON, unchanged read retry counts and
single-attempt writes. The tests make **no live requests**, introduce no sleep
delays, and do not depend on an actual outage.

Regression coverage checks that existing recent-listens and new playlist tools
return the same error contract through the registry, that batch verification
preserves diagnostic details, and that an Ollama timeout after a successful
catalog lookup is reported as a model failure rather than a catalog failure.
Private exception messages, URLs, usernames, headers and response bodies are
not copied into network error results or traces. Synthetic error messages include
these values to catch accidental disclosure.

## Reading failure traces

Tool failures use `ok=false`, `error`, and `error_category`:

| Category | Meaning |
| --- | --- |
| input | Invalid arguments or HTTP 400 |
| resource | Missing resource (HTTP 404), declined write, or exhausted tool budget |
| transient | Timeout, connection/protocol failure, or HTTP 408/429/500/502/503/504 |
| fatal | Authentication/access error, malformed service response, policy stop or unexpected implementation error |

Structured `error_details` are carried through the registry into tool result
summaries. A failed `llm_call` now records the same safe diagnostic fields.
For example, a ListenBrainz read timeout can have:

```json
{
  "service": "ListenBrainz",
  "operation": "read",
  "exception_type": "ReadTimeout",
  "timeout_phase": "read",
  "timeout_seconds": 20.0,
  "attempt": 1
}
```

`timeout_seconds` is the **configured phase timeout**, not a measured total
deadline. `elapsed_ms` in the surrounding trace event is measured wall time;
it may include throttling or retries. HTTP errors include `status_code`; uncertain
writes include `outcome_unknown=true` and must be inspected before retrying.
Diagnostics contain operational facts, not raw exception text, endpoints, tokens,
request payloads or server response bodies. Existing read timeout/retry policies
are unchanged; writes still have a 15-second timeout and no transport retry.

Distinguish `tool_call` from `llm_call`: successful MusicBrainz tool events followed
by an Ollama generation timeout mean catalog retrieval succeeded but synthesis
failed. Successful evidence remains in the conversation; generation is not
silently retried. A timeout alone does **not** establish that a service is down,
that credentials are wrong, or that the user's connection is broken. The system
prompt instructs the model to report observed failures and uncertainty; this is
not a guarantee against every unsupported model claim.

## Test Coverage

No measured coverage percentage is asserted here. Passing tests demonstrate the
specific cases exercised, not general model accuracy or current service uptime.
