# Encore CLI

Online CLI runs enable semantic and episodic memory, compression, historical composites, planning and validation by default. Procedural memory and ReAct are core components. Python constructor defaults are unchanged for embedded callers and existing tests.

```bash
uv run python src/code/agent.py --interactive --debug
uv run python src/code/agent.py --local-only "Find five recordings by Benny Goodman"
uv run python src/code/agent.py --interactive --disable semantic --disable episodic
uv run python src/code/agent.py --deep --disable episodic "Explain the evolution of swing"
uv run python src/code/agent.py --mode offline "Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID."
```

`--disable` is repeatable: semantic, episodic, compression (alias working-memory), planning, validator, history-composites, retries. Disabling historical composites also disables dependent planning. Legacy positive flags are accepted silently for compatibility; disable always wins. Offline mode disables indexed semantic and persistent episodic memory; scripted offline also disables planning. Offline Ollama remains restricted to numeric loopback. The existing approval and session-only policies remain unchanged.

Online defaults may write user-scoped episodic summaries to SQLite and send selected memory inputs to the configured Ollama host. Configure ENCORE_USER_ID or LISTENBRAINZ_USER, and provision the embedding model and semantic index as described in the memory docs. Without an identity, startup fails with guidance to disable episodic memory. Enabled episodic memory prohibits OpenAI escalation; disable it explicitly to permit cloud reasoning. Disabling episodic memory does not delete existing data or disable legacy preference tools. `--local-only` does not disable provider network access.

Compression threshold defaults to 0.70 and recent message count to 6. Use `--compression-threshold` and `--compression-keep-recent` to tune them. `--max-steps` and `--max-tool-calls` retain their defaults of 12 and 16. `--json` emits structured final answers. `/clear` resets in-process conversation state, not persistent memory.

For historical comparisons explicitly disable components absent in the baseline. Old positive flags no longer define an exclusive feature set.

## Local memory administration

```bash
uv run python src/code/agent.py --memory
uv run python src/code/agent.py --forget
uv run python src/code/agent.py --memory --json
```

`--memory` inspects persistent recall counts and `--forget` previews and deletes
user-scoped local recall memory after explicit `yes`. Both are standalone commands
and bypass agent initialization and all inference/provider calls. Identity is
`ENCORE_USER_ID`, falling back to `LISTENBRAINZ_USER`. In interactive mode use
`/memory` or `/forget`; successful `/forget` also clears the conversation, session
policy/evidence and transient recording verification cache. `/clear` only resets
the conversation. Administration is unavailable in offline mode. Other users,
shared knowledge, remote data and the local playlist safety ledger are preserved.
Logs, backups and unregistered checkpoint files are not erased. See
[MEMORY_DELETION.md](MEMORY_DELETION.md) for the full scope and limitations.

## Runtime resilience and fault ablations

Direct HTTP read retry and bounded artist-browse fallback are enabled by default.
Use `--disable retries` to ablate those two behaviors (existing rate limiting,
Retry-After cooldown and the separate Wikipedia MCP retry policy remain).

`--fault` accepts `http-429`, `http-503`, `timeout`, `malformed-response`,
`provider-unavailable`, or `invalid-tool-arguments` in scripted offline mode only.
Use a supported synthetic prompt; fault injection is off by default.

```bash
uv run python src/code/agent.py --mode offline --fault http-429 --debug \
    'Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID.'
uv run python src/code/agent.py --mode offline --fault http-429 --disable retries --debug \
    'Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID.'
uv run python scripts/evaluate_resilience.py
```

Uncertain-write injection is benchmark/test-only; offline CLI never authorizes
account changes. See [RUNTIME_RESILIENCE.md](RUNTIME_RESILIENCE.md) for bounds,
trace events, evaluation methods and limitations.
