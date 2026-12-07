# Milestone 0E — Working-memory compression

## Purpose and design

Restore bounded model-context compression from the midterm without changing
Encore's ReAct execution semantics. The submitted midterm used a 70% trigger,
a six-message recent window, archived raw messages and summarized older context.
This implementation retains those trigger/window defaults but uses deterministic
extractive compaction instead of an additional summarization model call.

Compression is **opt-in** (`--working-memory`), so earlier benchmarks and
normal runs retain their prior behavior. `--disable compression` provides an
ablation switch. No new dependency, database, network request, or commercial
model call is required by the compression algorithm.

### Authoritative state versus model context

`EncoreAgent.ask()` still constructs the full transcript. The ReAct loop,
registry, tool log, validator, history controller, approval gate, verified
recording allow-set, and conversation persistence retain their original data.
Only `model_chat()` passes a compact projection to Ollama when enabled. The
historical controller already supplies a compact action/evidence state, so its
model calls are excluded from this additional compression pass. Router,
planner, validator, episodic summarizer, embedding, and cloud calls are also
outside this scope.

`working_memory.py` is a pure transformation except for reading configured
secret values for redaction. It does not alter or persist the original messages.
A compacted projection is regenerated from the original transcript for each
eligible call; it does not recursively summarize prior summaries. Clearing the
conversation clears the full in-process transcript as before. This restoration
does not introduce a disk-backed raw-transcript archive or cross-session working
memory. Persistent session memory is the separate 0C episodic store.

### Budget policy

The budget is the existing `OLLAMA_NUM_CTX` setting. The pre-call estimate is
approximately `ceil(UTF-8 JSON bytes / 4) + 4 * message_count`, including the
actual provider tool schemas. The default trigger is 70% of the context
window. The estimator is not the Ollama tokenizer, and the threshold is a
pressure indicator, not a guarantee of sufficient space for generation.

The algorithm preserves every system message, every user message (including
original constraints and the current goal), and at least the six most recent
messages verbatim. It expands protection to the start of an assistant/tool
exchange if the recent boundary cuts through one. Malformed or incomplete
exchanges are not transformed. Completed older exchanges can be collapsed into
one explicitly historical, untrusted assistant message. Older exchanges in the
current turn keep their actual tool-call and tool-result protocol roles and
arguments; only observations are compacted. Structured recording identities,
artist credits, dates, durations, counts, errors, source references, and other
recognized fields remain exact unless credential redaction is required. Long
nonprotected prose is excerpted (480 characters by default); extracted UUIDs
and URLs outside the excerpt are retained without claiming fresh verification.
No new factual claims are generated. Only candidates with a positive estimated
saving are adopted.

Compression is lossy for older prose. It does not guarantee retention of every
fact embedded in free text, and protected content, large structured results,
or schema overhead can still exceed the target. If no safe reduction is
possible, the original context is forwarded and the trace records the pressure.
If the projection raises an exception, the original context is forwarded and a
`working_memory_error` event is recorded. Compression does not reset execution
budgets, rerun writes, add tools, or alter authorization. Historical excerpts
are not fresh verification or permission to replay a write.

## Run

From the repository root, enable compression for an interactive local session:

```bash
uv run python src/code/agent.py \
    --mode online --local-only --working-memory \
    --semantic --interactive --debug
```

The ordinary trigger is appropriate for actual runs. To exercise compression
in a short smoke test, use a deliberately lower threshold and a shorter recent
window (these are **test-only** settings):

```bash
uv run python src/code/agent.py \
    --mode online --local-only --working-memory \
    --compression-threshold 0.20 --compression-keep-recent 2 \
    --semantic --interactive --debug
```

Enter several substantial knowledge requests into the **same** process, then
ask a follow-up referring to a prior answer. For example:

1. Use `search_music_knowledge` to retrieve up to ten sections about MusicBrainz
   recording and artist searches. Explain the differences with sources.
2. Use `search_music_knowledge` to retrieve up to ten sections about ListenBrainz
   playlist operations. Explain the write requirements and sources.
3. Which source from the first answer explained the recording artist field?
   Do not create or edit a playlist.

The queries are suggestions rather than a guaranteed compression trigger:
short observations may already be compact. Continue with additional retrieval
turns if no savings occur. Start a fresh process for each ablation condition;
use the same user prompts and model configuration. Do not include secrets in
these test prompts.

Repeat with `--working-memory --disable compression` to compare uncompressed
execution. No compression events are expected in the disabled condition.

## Trace inspection

```bash
jq -c 'select(.event | startswith("working_memory_"))' \
    "$(ls -t traces/*.jsonl | head -n 1)"
```

- `working_memory_config`: threshold, recent-window length, context budget,
  and scope.
- `working_memory_budget`: no reduction, with reason and threshold status.
- `working_memory_compression`: estimated tokens before/after, saved tokens,
  number of transformed messages and collapsed exchanges, and whether the
  post-compression estimate is below the trigger.
- `working_memory_error`: type-only failure and original-context fallback.

The compression-specific events contain numeric metrics and policy labels, not
raw prompts, observation contents, credentials, or summaries. Existing trace
behavior is unchanged.

For actual provider token counts, inspect the existing `ollama_metrics` events:

```bash
jq -c 'select(.event == "ollama_metrics") |
    {prompt_eval_count, eval_count, num_ctx, elapsed_s}' \
    "$(ls -t traces/*.jsonl | head -n 1)"
```

Save the on/off traces separately. Compare matching inference steps, not just
whole-session totals: real models may select different tools or stop at
slightly different steps. Do not claim that the estimate equals actual token
usage, or that compression proves language-model recall accuracy.

## Controlled fixture ablation

```bash
uv run python scripts/evaluate_working_memory.py
```

The script feeds the same synthetic 12-turn transcript to the disabled and
enabled configurations and measures estimated size and exact retention of
structured recording records, all system/user messages, and message count.
There is no LLM, provider traffic, or disk state involved. Save results:

```bash
uv run python scripts/evaluate_working_memory.py \
    > evals/working_memory_results.json
```

Packaging-environment result (8,192-token synthetic budget): 14,122 estimated
input tokens without compression, 5,512 with compression, a 60.97% reduction.
All 12 fixture recording records and all system/user messages were retained.
These are synthetic estimates, not live Ollama token measurements or a
benchmark of end-to-end factual recall. The uncompressed fixture exceeds its
configured synthetic budget; the evaluation does not submit it to a model.

## Tests

```bash
uv run pytest -q tests/test_working_memory.py
uv run python -m pytest tests/unit
uv run pytest -q
```

The supplied suite checks threshold/ablation behavior, schema overhead,
nonmutation, exact goal and constraints, structured recording fields, active
protocol pairing, parallel-call boundaries, malformed exchanges, failed
writes, UUID/source retention, credential redaction, delimiter escaping,
repeated projections, protected-context pressure, and metrics-only traces.
The additional offline integration test exercises the real agent/loop and
validator with fixture providers, tests preservation of original history,
checks verified recording state, compares final answers and tool outcomes
with compression on/off, verifies denied writes and clears the conversation.
It requires the complete repository. The packaging environment ran the 20
standalone cases; the integration case was skipped because the full checkout
is not available there. Run the full suite locally before marking 0E complete.
