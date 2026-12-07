# Milestone 0C — Episodic memory

## Scope and provenance

This stage restores the episodic-memory behavior from the midterm candidate revision
`06d1801cd3872ef986ac7f1607404d740d46cb23` in CSCI391-Agentic-DJ. It builds on the
Milestone 0B procedural prompts and corrected online/offline runtime files, not the
older agent currently visible at the remote repository head. No change is needed to
ReAct, planning, validation, routing, MusicTools, or the provider APIs themselves.

The implementation uses a new `episodes_v1` table in the existing MusicTools SQLite
memory database (`memory/encore.sqlite3` by default). SQLite stores normalized local
embedding vectors and uses exact cosine similarity over a small bounded user-scoped
collection, rather than restoring ChromaDB as another dependency. No old Chroma data
or legacy lexical entries are silently imported. The existing `search_past_sessions`
tool uses episodic retrieval when enabled and retains its previous behavior otherwise.

## Enable and configure

Episodic memory is enabled by default in online CLI runs. Use `--disable episodic` to opt out. The
configured Ollama host may be on another machine; it receives the selected summary
input, quality review input, embedding documents and retrieval queries. This is not
an entirely disconnected runtime. Enabled episodic memory disables OpenAI reasoning, requires `--disable episodic` for
`--deep`, and is unavailable in offline mode. It requires a configured user identity
(`ENCORE_USER_ID`, falling back to `LISTENBRAINZ_USER`) and the embedding model on the
configured Ollama server. On the server, run:

```bash
ollama pull nomic-embed-text
```

Optional `.env` setting:

```dotenv
OLLAMA_EMBED_MODEL=nomic-embed-text
```

Changing the configured embedding model with existing episodes is rejected. A model
name is not an immutable digest; if weights are changed under the same model name,
re-index or create a new user namespace. The store checks dimensional compatibility.
No model download happens automatically in the agent. Both the summary and its separate
quality review use the existing configured local text-generation model.

## Two-session live acceptance test

Use a dedicated synthetic user identity so experiments do not mix with real memories.
These commands invoke separate CLI processes with independent working histories.

```bash
ENCORE_USER_ID=encore-m0c-smoke uv run python src/code/agent.py \
    --mode online --local-only --debug \
    'I prefer instrumental swing jazz when studying. Remember this preference for future sessions.'

# Save the first trace before starting the second process.
FIRST_TRACE=$(ls -t traces/*.jsonl | head -n 1)

ENCORE_USER_ID=encore-m0c-smoke uv run python src/code/agent.py \
    --mode online --local-only --debug \
    'Use search_past_sessions to tell me what kind of music I previously said helps me study.'
SECOND_TRACE=$(ls -t traces/*.jsonl | head -n 1)

jq -c 'select(.event | startswith("episodic_"))' "$FIRST_TRACE"
jq -c 'select(.event | startswith("episodic_"))' "$SECOND_TRACE"
```

For Bash-compatible shells, the variables above keep the two trace paths separate.
If running these commands in Fish, use `set FIRST_TRACE (ls -t traces/*.jsonl | head -n 1)`
and the corresponding `SECOND_TRACE` assignment.

Expected evidence, not a guaranteed model outcome:

- First trace: `episodic_config`, two successful `episodic_inference` events (summary
  and quality), and `episodic_write` with `quality_flag="good"`.
- Second trace: `search_past_sessions` tool call, `episodic_read` with a positive
  trusted count, and `episodic_skip` with `reason="recall_turn_not_reindexed"`.
- The second response should recall instrumental swing jazz for studying, rather
  than assert a new preference. No provider catalog lookup is required for this
  example. Inspect the actual answer; a tool call alone does not prove correct recall.
- Both runs have `used_openai=false`. If memory processing fails, the returned
  agent answer is preserved, a safe `episodic_error` is traced, and a CLI notice
  reports that memory was not saved.

## Summary and quality contract

Each completed turn on the normal execution path is a candidate for an episode.
In one-shot CLI use, that turn is the session; in interactive use, each completed
turn is considered separately. Early pre-execution failures do not generate episodes.
The restored six-array summary schema is:

- `decisions`: literal descriptions of successful executor-observed write tool
  outcomes; not claims of independent readback or inferred remote postconditions.
- `preferences`: verbatim explicit user-authored preference clauses. The code
  recovers missing literal clauses but flags unsupported generated preferences.
- `open_threads`: unresolved requests or future work, reviewed as historical context.
- `key_facts`: verbatim excerpts from a non-low-confidence final answer that
  actually received a validator `pass`.
- `errors`: literal observed tool/error-category descriptions.
- `topics`: short retrieval labels.

The summary uses the restored `prompts/episodic_summary_v1.md`; the separate review
uses `prompts/episodic_quality_v1.md`. Both have bounded schema validation and at
most two generation attempts. Prompt hashes and per-attempt status are traced.

The memory layer receives the final returned answer after validator execution, not
raw `final_answer` tool arguments or rejected draft responses. If validation was
skipped, disabled, failed open, blocked or exhausted, no final-answer facts are
passed to the summary model. Explicit user statements and observed tool-status
metadata can still be summarized. A successful validator pass is not a universal
factual guarantee; its existing scope remains unchanged.

Quality is good when `consistent=true` and `score>=0.8`. Deterministic checks flag
unsupported preferences, write assertions, error claims, key facts and introduced
UUIDs even if the LLM review passes. Suspect episodes retain their review and
summary for local inspection, are indexed by the original goal only, and expose no
suspect summary text to the agent. They do not merge into trusted episodes. Recall
turns are not re-indexed; this prevents feedback loops in memory, but also means
mixed recall/new-preference turns are not saved by this stage. Use separate turns.

## Retrieval, deduplication, retention

Defaults retained from the midterm: cosine duplicate threshold 0.93; TTL 90 days
from last update; cap 50 episodes per user; recency weight 0.2; decay scale 30 days.

```
score = 0.8 * cosine_similarity + 0.2 * exp(-age_days / 30)
```

The new implementation excludes candidates with cosine similarity below 0.20,
penalizes suspect metadata by 0.65, and prioritizes trusted matches. This threshold
is a design choice, not a measured retrieval-quality optimum. Episodes merge only
when the semantic threshold is met and preference, decision, key fact, open thread,
error content and outcome agree; conflicting preferences remain separate and dated.
The original vector remains associated with a merged episode; its topics and trace
IDs are combined and bounded. Search and writes prune expired/over-cap records.

Search outputs are bounded in size. They contain date, quality, score, and warnings
that prior preferences may be stale. Memory is not fresh catalog evidence and does
not grant authority for any tool write. The existing approval and verification gates
are unchanged. Retrieval is still selected by the existing router/model; it is not
mandatory for every natural-language recall request.

## Safety and data lifecycle

Known configured secrets and recognizable credential-bearing strings are rejected
before summarization/embedding/storage; raw provider payloads, model drafts, tool
arguments and headers are not supplied to the summarizer. This is conservative
filtering, not a guarantee against arbitrary sensitive data in free text. Prompts
and retrieved memories are data, not authority. Debug output can contain user
queries and final answers; inspect traces before sharing.

SQLite is plaintext. Keep the local memory directory private and outside version
control. New episode database files created by the episodic store use mode 0600 on
POSIX; existing database permissions are not changed. `EpisodicStore.delete_user()`
performs scoped logical deletion of episodes only. Milestone 0F adds `--forget`
and `/forget` to delete the configured user's episode rows (including vectors and
quarantined episodes), preferences and legacy recall entries together. The local
playlist creation ledger, other users and remote playlists are preserved. See
[MEMORY_DELETION.md](MEMORY_DELETION.md) for confirmation, limitations and future
checkpoint integration. Old traces, backups and physical copies are not erased.

Offline mode strips injected persistent episodic services and continues to use the
isolated synthetic runtime. The new tests require no live Ollama or provider server.

## Tests

```bash
uv run python -m pytest -v tests/test_episodic_memory.py
uv run python -m pytest tests/unit
uv run python -m pytest -q
```

Packaging verification: 28 standalone tests passed, two full-agent integration tests
skipped because the full repository could not be cloned in the packaging environment.
The complete target checkout is needed to execute the two independent-agent session
and offline isolation tests. Live model behavior and actual embeddings are unverified
until the two-session acceptance test succeeds. Test embeddings are controlled
fixtures, not evidence of live semantic retrieval accuracy.

## Completion criteria

- [x] Structured episodic summary and independent review implemented.
- [x] Persistent scoped vector storage and semantic retrieval implemented.
- [x] Deduplication, recency, TTL, cap, quality flags, and credential filtering implemented.
- [x] Post-validation integration, trace evidence, and offline isolation implemented.
- [x] Standalone tests passed.
- [ ] Full-agent integration and regression suite passed in the target checkout.
- [ ] Live independent-session write and successful recall demonstrated.
- [x] Local transactional recall deletion implemented (Milestone 0F).
- [ ] Full-checkout/live deletion acceptance and future checkpoint-store integration.
