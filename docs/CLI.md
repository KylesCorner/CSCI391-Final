# Encore CLI

Online CLI runs enable semantic and episodic memory, compression, historical composites, planning and validation by default. Procedural memory and ReAct are core components. Python constructor defaults are unchanged for embedded callers and existing tests.

```bash
uv run python src/code/agent.py --interactive --debug
uv run python src/code/agent.py --local-only "Find five recordings by Benny Goodman"
uv run python src/code/agent.py --interactive --disable semantic --disable episodic
uv run python src/code/agent.py --deep --disable episodic "Explain the evolution of swing"
uv run python src/code/agent.py --mode offline "Find recordings by Benny Goodman"
```

`--disable` is repeatable: semantic, episodic, compression (alias working-memory), planning, validator, history-composites. Disabling historical composites also disables dependent planning. Legacy positive flags are accepted silently for compatibility; disable always wins. Offline mode disables indexed semantic and persistent episodic memory; scripted offline also disables planning. Offline Ollama remains restricted to numeric loopback. The existing approval and session-only policies remain unchanged.

Online defaults may write user-scoped episodic summaries to SQLite and send selected memory inputs to the configured Ollama host. Configure ENCORE_USER_ID or LISTENBRAINZ_USER, and provision the embedding model and semantic index as described in the memory docs. Without an identity, startup fails with guidance to disable episodic memory. Enabled episodic memory prohibits OpenAI escalation; disable it explicitly to permit cloud reasoning. Disabling episodic memory does not delete existing data or disable legacy preference tools. `--local-only` does not disable provider network access.

Compression threshold defaults to 0.70 and recent message count to 6. Use `--compression-threshold` and `--compression-keep-recent` to tune them. `--max-steps` and `--max-tool-calls` retain their defaults of 12 and 16. `--json` emits structured final answers. `/clear` resets in-process conversation state, not persistent memory.

For historical comparisons explicitly disable components absent in the baseline. Old positive flags no longer define an exclusive feature set.
