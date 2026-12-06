# Runtime modes — Milestone 0

The current final-project agent supports explicit `--mode online` (default) and
`--mode offline`. `--local-only` only disables OpenAI; it does not disable live
music-provider network access.

## Online mode

```bash
uv run python src/code/agent.py --mode online --local-only --debug \
    "Find one recording of Minor Swing by Django Reinhardt. Include the recording MBID."
```

This uses the configured Ollama endpoint and the existing live providers. OpenAI
remains available if `--local-only` is omitted. A successful live search, a
relevant answer and `runtime_mode.mode=online` are acceptance evidence. HTTP
503/504 or model errors are failed live smoke attempts, not proof of a provider
outage or of an implementation regression. Repeat the smoke test when possible.

## Offline mode (no network or model server)

```bash
uv run python src/code/agent.py --mode offline --json \
    "Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID."
```

Offline mode uses a small **synthetic** provider data set, not a snapshot of a
real catalog or user account. The default `scripted` inference fixture exercises
the real router, ReAct loop, tool registry, MusicTools verification and validator
interfaces, but does not measure LLM behavior. It recognizes the exact requests
below. Unrecognized requests receive a limitation rather than a fabricated answer.

| Exact request | Expected behavior |
|---|---|
| Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID. | One synthetic recording, batch verification, validator pass |
| Show one recent listen for fixture-account. | One synthetic listen |
| Summarize the Wikipedia article about Fixture Artist. | Synthetic article summary |
| Find one recording of Missing Song by Fixture Artist. Include the recording MBID. | No matching fixture; low confidence |
| Create a playlist named Fixture Playlist. | Write denied; no playlist created |

The fictional recording has MBID `22222222-2222-4222-8222-222222222222`.
Its URL and the synthetic Wikipedia URL are fixture identifiers, not independently
verified real-world resources. The CLI banner labels the run synthetic; the
catalog answer uses the canonical `Fixture Swing — Fixture Artist. Recording
MBID: ...` format so that a display prefix is not mistaken for part of the title
by the production validator. Supported scripted fixture answers are expected to
pass without revision. Unexpected requests for a scripted revision raise an
explicit adapter error, rather than returning placeholder content; the existing
validator fail-open policy remains unchanged. No live MusicBrainz/ListenBrainz/Wikipedia clients
or cloud model clients are constructed. Unimplemented provider operations return
resource errors. The real MusicTools receives a temporary database and a synthetic
account; all writes (including preference writes) are denied. The temporary
storage is deleted on exit; execution traces remain. The existing `.env` may be
loaded by imported modules, but the fixture adapters do not use real credentials.
No dependency download should be needed in a previously synchronized environment;
use `uv run --no-sync` for an already installed, disconnected environment.

## Offline music providers with real local Ollama inference (optional)

```bash
OLLAMA_BASE_URL=http://127.0.0.1:11434 uv run python src/code/agent.py \
    --mode offline --offline-model ollama --debug \
    "Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID."
```

This allows inference only through a numeric loopback endpoint, not a remote
Tailscale host, and disables environment proxies and redirect following. It uses
the existing model/context/timeout environment configuration. A local Ollama
server with downloaded local model weights is required. A loopback service could
itself forward requests; use the scripted model for a network-independent check.
`--deep` is rejected in offline mode. The scripted model does not implement the
planner; use real local inference for that experiment. The fixture data set is
not sufficient for a full historical-workflow evaluation or the midterm benchmark.

## Acceptance tests and evidence

```bash
uv run python -m pytest tests/unit
uv run python -m pytest -v tests/test_runtime_modes.py
uv run python -m pytest -q
```

The runtime tests include integration cases that deny DNS, sockets, HTTP requests
and live client construction while executing the real agent with fixtures. They
verify synthetic account isolation, denied writes, temporary data cleanup, and
no validator execution error. They do not replace live-provider tests.

After each CLI smoke test, inspect the corresponding trace:

```bash
jq -c 'select(.event == "runtime_mode" or .event == "route" or .event == "tool_call" or .event == "validator_outcome" or .event == "turn_result")' \
    "$(ls -t traces/*.jsonl | head -n 1)"
```

Acceptance checklist:

- [ ] Live online smoke succeeds and the trace identifies live providers.
- [ ] Offline catalog smoke returns the synthetic recording and the trace identifies fixture providers.
- [ ] Offline network-denial integration tests pass in the full checkout.
- [ ] `python -m pytest tests/unit` passes in the project's uv environment.
- [ ] Full regression suite passes.

This increment does not restore midterm retry/fault-injection parity, all memory
stores, checkpoint deletion, or the full offline benchmark. These remain separate
Milestone 0 tasks. Do not treat synthetic replay as live model accuracy evidence.
