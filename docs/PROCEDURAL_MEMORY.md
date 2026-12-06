# Milestone 0B — Procedural memory restoration

## Scope

Restore version-controlled procedural instructions and the original reference corpus without replacing the current ReAct engine, router, planner, validator, tool registry or approval/verification policies.

- Midterm source: [finished midterm](https://github.com/KylesCorner/CSCI391-Agentic-DJ/commit/06d1801cd3872ef986ac7f1607404d740d46cb23).
- Rewrite starting point: [current final revision](https://github.com/KylesCorner/CSCI391-Final/commit/5fc87612aa499fb25f095d2807b3d5312e9ba075).
- `agent.py` is a complete replacement derived from the final revision; the existing bundled prompt constants remain the fallback.

## Active prompt configuration

| File | Runtime role |
|---|---|
| `prompts/system_v2.md` | Base agent instructions, adapted midterm guidance and six decision examples |
| `prompts/history_v1.md` | Existing read-only On This Day instructions |
| `prompts/cloud_v1.md` | Existing OpenAI specialist instructions |
| `prompts/system_v1.md` | Historical midterm reference; inactive |
| `prompts/episodic_summary_v1.md` | Preserved for Milestone 0C; inactive |
| `prompts/episodic_quality_v1.md` | Preserved for Milestone 0C; inactive |

The loader selects fixed filenames from a repository-relative directory, independently of the working directory. Prompts are loaded once per agent instance. A missing, unreadable, oversized, incorrectly encoded or core-mismatched file falls back to the bundled prompt. The versioned file must retain the exact protected core text. The prompt files are trusted developer configuration; they do not themselves enforce security. Actual permission checks and execution budgets remain in code. Planner, router and validator prompts are unchanged.

Each turn logs `procedural_memory` with the configured version, source (`versioned_file` or `bundled`), effective prompt SHA-256 and fallback reason for each component. The event logs configured prompts, not which providers were actually called. It does not contain the prompt text or user data. This provenance supports repeatable experiments. Changing prompt content can change model behavior; passing unit tests does not establish that live accuracy or latency improves.

## Knowledge corpus

Six midterm documents have been restored under `knowledge/`. See `docs/KNOWLEDGE_CORPUS.md`. These historical notes have not been revalidated against live API documentation. They are not loaded into the system prompt, and this stage does not index or retrieve them automatically. Semantic indexing and retrieval evaluation remain Milestone 0D.

## Acceptance tests

From the final repository root:

```bash
uv run python -m pytest -q tests/test_procedural_memory.py
uv run python -m pytest -q tests/unit
uv run pytest -q
```

The standalone bundle passed 11 tests; one full-agent wiring test was skipped because the bundle does not include the provider and execution modules. The full checkout should execute that integration test rather than skip it.

Read-only live smoke test:

```bash
uv run python src/code/agent.py --local-only --debug \
    'Find five recordings of Minor Swing by Django Reinhardt. Include verified recording MBIDs.'
jq 'select(.event == "procedural_memory")' "$(ls -t traces/*.jsonl | head -n 1)"
```

Expected: `prompts.system.version` is `system_v2`, `source` is `versioned_file`, the hash is present, and `fallback_reason` is null. The ordinary route, tool and validator events should still be present. Provider results and model judgments may vary. For planner integration, repeat an existing On This Day smoke query with `--history-composites --planning` and verify the corresponding plan and validator outcomes.

## Remaining work

Milestone 0B is implemented; full regression and live smoke acceptance remain to be verified on the target environment. No episodic persistence, semantic retrieval, working-memory compression, `--forget`, checkpoints, offline runtime or write-policy parity changes are included. The previous midterm prompt mentions legacy tools and policies; only the adapted version is active. Additional prompt guidance increases the input context, and its live latency and answer-quality impact is not yet measured.
