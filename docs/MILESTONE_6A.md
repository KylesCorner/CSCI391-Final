# Milestone 6A — Pipeline infrastructure (experimental)

This is an additive, isolated implementation. It does **not** replace the
existing `EncoreAgent`, change its defaults, alter the 0H evaluation harness,
or implement the production specialist agents yet. Preserve the frozen
single-agent baseline and its source fingerprint before overlaying these files.

## Topology and responsibilities

```mermaid
graph TD
    S[Supervisor] --> H[History research]
    H --> M[Recording matching]
    M --> C[Optional curation]
    C --> F[Supervisor final response]
    H -.-> D[(SQLite checkpoints)]
    M -.-> D
    C -.-> D
```

- Research is required; it passes typed, date-verified historical events.
- Matching is required; it passes only verified recording identities related
  to events received from research.
- Curation is optional; it can rank/subset verified recording IDs. An error
  falls back to the first verified recordings, reports unavailable personalization
  where requested, and returns low confidence. No new IDs may be introduced.
- The supervisor is the sole intended approval requester and episodic-memory
  writer when those integrations are added. **6A performs neither operation.**
  All tool dispatch is read-only. Do not route writes into this pipeline.

## Files

- `src/code/ensemble/messages.py`: Pydantic v2 versioned request, typed stage
  inputs and outputs, date and identity constraints.
- `src/code/ensemble/checkpoints.py`: SQLite stage outputs, durable shared step
  count, scope checking, logical deletion, Linux process locking.
- `src/code/ensemble/pipeline.py`: bounded stage loops, static tool allowlists,
  send/receive validation, checkpoints, resume, optional fallback and metadata
  traces. `StageAgent` is a protocol, not a concrete specialist.
- `tests/test_ensemble_pipeline.py`: synthetic agent/provider tests, including
  a separate process that exits inside the matching stage.

## Execution semantics

`Pipeline.start(scope, request, max_steps=25)` creates a new run. `scope`
comes from trusted application configuration, never from model output or an
untrusted prompt. `Request.run_id` is a caller-created `uuid4().hex`.
`Pipeline.resume(scope, run_id)` reconstructs previous stage messages and
begins the first incomplete stage, without rerunning completed stages.

Each stage has its own `start`, `choose`, `observe`, and `finish` methods and
private mutable state. The supervisor reserves one persisted shared step before
calling `choose`. If it returns an `Action`, dispatch passes through a static
stage allowlist and the existing registry's `metadata().read_only` check, then
calls `execute_tool` and returns the observation to that stage. If it returns
`None`, the stage emits its final typed message. That final decision consumes a
step as well. This is a run-level decision budget, not a count of provider HTTP
attempts or model tokens. 6B must ensure one model decision per choose and
respect the underlying provider retry policy. Do not expose raw clients to agents.

The budget is persisted before a decision, so a crash may consume one step
without a successful action. Resume preserves the original maximum; it never
resets the count. No completed stage can be overwritten. An unfinished read-only
stage may be replayed from its beginning. No within-stage action replay or write
idempotency is implemented. Database-level exclusive locking prevents concurrent
supervisors (including different runs in the same store); a dead process releases
the lock. The SQLite path must be on a local Linux filesystem.

| Condition | Result |
|---|---|
| Enough verified recordings; requested personalization applied | `answered` |
| Too few matches, unavailable requested personalization, or optional failure | `answered_low_confidence` |
| Required stage exception or invalid message | `stuck` (resume incomplete stage) |
| Shared budget exhausted | `budget_exceeded` (resume does not replenish budget) |
| Forbidden tool or non-read-only tool | `policy_halt` |

A valid message is not necessarily factually true: schemas constrain shape,
calendar date, source URL syntax and cross-stage membership, but do not prove
Wikipedia facts or catalog identities. Concrete 6B agents must reuse existing
`HistoryEvidence` and registry verification logic, not synthesize evidence from
model text. The test agents intentionally return synthetic evidence; they do not
satisfy the rubric's genuine specialist-agent requirement. The supervisor runs
separate stage loops, but the LLM-driven decision policies are not yet built.

## Tracing and privacy

`agent_msg` events record accepted/rejected headers and direction; `checkpoint`
records completion; `resume` records completed stage count and next stage;
`agent_step`, `agent_error` and `pipeline_outcome` record execution metadata.
Every emitted event includes `run_id`, `agent` and `stage`. Payloads, account
scope, raw prompt, raw provider results, raw listening data, and exception text
are deliberately omitted. A real trace sink may write these to the existing
JSONL implementation; stage providers still need the existing sanitized trace
integration. The output status is not a correctness grade.

Use a dedicated private directory such as `checkpoints/ensemble/` (0700) and
`checkpoints/ensemble/runs.sqlite3` (0600). Keep the entire `checkpoints/`
directory outside Git; check `.gitignore` before enabling persistent runs.
Checkpointed recording selections can reveal listening preferences even without
raw listens. Do not checkpoint private/no-save requests; session policy and
memory management integration are still pending. `Checkpoints.forget(scope)`
performs logical deletion, requires caller-side authorization and confirmation,
and is not forensic erasure. It is not wired into `--forget` yet. A process
crash does not bypass filesystem or user-scope boundaries; a user with direct
filesystem access can still alter stored records. This is not a cryptographically
authenticated message protocol or a sandbox for untrusted Python agents.

## Test

From repository root (Pydantic v2 must be available; currently MCP may supply it
transitively, but declare it explicitly in your environment if needed):

```bash
uv run pytest -q tests/test_ensemble_pipeline.py
uv run pytest -q
```

The first command is the new targeted suite; the second checks the existing
regressions after applying the archive. Run 0H before introducing architectural
changes so the baseline fingerprint remains comparable. The existing CLI remains
unchanged; no `--resume` or `--disable multi_agent` is claimed in this increment.

## Next: Milestone 6B

1. Implement concrete HistoryResearchAgent with runtime-discovered Wikipedia
   schemas and bounded event discovery/biography verification using the existing
   HistoryEvidence contract. Give it a distinct short system prompt.
2. Implement RecordingMatcherAgent with isolated state and independent local
   model action selection; enforce exact artist resolution and recording credit
   membership. Expose only the matching read tools and pass verified events
   through typed inputs.
3. Implement optional PlaylistCuratorAgent. Audit the existing configured-account
   preference adapter before allowing any additional read tools. Rank only verified
   IDs; never label ungrounded ranking as personalized. No raw listens in messages.
4. Integrate existing planning/validator/policy/episodic ownership at the
   supervisor boundary and preserve offline and local-only operation. Then add
   CLI routing, `--resume <run_id>`, `--disable multi_agent`, scope deletion and
   final response rendering (6C/7). Use the strongest frozen single-agent control
   and existing evaluation harness for 6D.
