# Milestone 6C — Ensemble CLI and supervisor integration

**Status:** Implementation package; synthetic adapter/infrastructure regressions
executed. Live integration and full regression remain to be demonstrated on the
complete repository. Requires applied 6A and 6B files. No remote repository
mutation was performed. Existing `agent.py` is deliberately untouched.

## 1. Architecture and routing

```mermaid
flowchart TD
    U[encore.py / CLI] --> S{Supervisor routing}
    S -->|unsupported / private / offline / deep / disabled| B[Existing EncoreAgent.ask]
    S -->|supported online On This Day| R[HistoryResearchAgent]
    R -->|ResearchMessage v1| M[RecordingMatcherAgent]
    M -->|MatchingMessage v1| C[PlaylistCuratorAgent]
    R --> DB[(Private SQLite checkpoints)]
    M --> DB
    C --> DB
    C --> F[Deterministic final rendering]
    F --> V[Existing FinalAnswerValidator]
    V --> A[AgentResult and session evidence]
    A --> E[Supervisor-owned episodic memory, if eligible]
```

The two specialist loops remain independent, model-driven and local. The
curator is deterministic. The supervisor alone owns pipeline dispatch,
checkpointing, answer validation, session updates and eligible episodic writes.
The existing single-agent executor remains the only path with write-capable
tools and human approval. The ensemble is read-only, and its matches do not
update the music mutation-verification cache or authorize later writes.

Routing recognizes the existing `is_history_recording_request`, supported genre
and requested date/count/personalization parsers. Scope must be configured.
Session-private requests bypass the durable ensemble. Explicit unsupported
genres, offline modes, general requests and `--deep` use the existing executor.
The normalized wire request does not encode arbitrary free-form constraints
or named-artist filters: the implemented slice is the generic date/genre/count
On This Day task. Do not use it as a general historical reasoning engine.

The supervisor's execution plan is the fixed three-stage DAG. Plan telemetry
identifies that origin explicitly. Existing dynamic Plan-and-Execute is
preserved on the single-agent path, but not integrated into the multi-agent DAG;
`--disable planning` on the ensemble suppresses its fixed-plan instrumentation,
not the required dependency ordering. Do not count that as a dynamic planner
ablation. `--disable history-composites` likewise affects the single-agent path;
the specialists do not run history composites. Semantic and compression
features are preserved in the single-agent path; specialists use compact
isolated state rather than the baseline general conversation compression.

## 2. Launch and comparison

```bash
uv run python src/code/encore.py --local-only --debug \
  --max-steps 35 --max-tool-calls 35 \
  "Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording."

uv run python src/code/encore.py --local-only --debug \
  --disable multi_agent --max-steps 35 --max-tool-calls 35 \
  "Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording."
```

The ensemble-aware entry point is separate so that existing scripts and the
0H evaluation harness continue to run the exact original `agent.py`. The old
parser's default behavior is unchanged. `--disable multi_agent` on the new
launcher delegates to `EncoreAgent.ask` using the same feature resolution,
provider construction, approval gate and underlying agent implementation.
CLI output formatting is not identical: the new JSON includes architecture and
run metadata; its debug output omits raw arguments. Do not infer equivalence
from the adapter tests alone; compare paired live outputs in 6D.

For controlled runs keep the same model, context, step/tool limits, date,
provider mode and other feature settings. Isolate memory and checkpoints across
experimental arms as appropriate. 6C does not update `scripts/evaluate_agent.py`:
6D must add an ensemble arm and prevent default local evaluation from becoming
a commercial experiment.

## 3. Persistence and interruption

Default path: `checkpoints/ensemble.sqlite3`. The parent directory must have
private permissions (0700), the database private permissions (0600). The default
path is ignored by Git. A custom checkpoint path can be selected with
`--checkpoint-db`; use a private, ignored directory. Linux `flock` serializes
specialist execution against one checkpoint database; the two Ollama parallel
slots do not change that. Independent checkpoint databases can support isolated
experiments but concurrent runs are not enabled by this launcher.

A run is keyed by generated run ID and configured exact user scope
(`ENCORE_USER_ID` or `LISTENBRAINZ_USER`). A personalized run also binds its
resume to the configured ListenBrainz account via a local SHA-256 fingerprint;
this is an integrity check, not anonymization or authentication. Scope comes
from configuration, not model arguments. The DB retains only normalized request
and derived stage messages, not original prose, credentials or raw listens.
The selection itself may still reveal preferences; treat the DB as private.

Step and tool-call charges are committed before selection/dispatch respectively.
A step includes stage termination decisions; a tool call counts one dispatched
logical read, not hidden HTTP retry attempts. A failed dispatch remains charged.
Budget exhaustion persists across resume, which never resets or enlarges a run's
budget. 6A/B databases migrate in place; old rows without the 6C account binding
are not accepted by the new CLI's resume (synthetic API compatibility remains).

An ID is emitted after the initial run row commits, before the specialist loop.
If interrupted during initial MCP discovery (before this point), start a new run.
After the ID is printed, terminate during matching, then run:

```bash
uv run python src/code/encore.py --local-only --debug --resume RUN_ID
```

Use the same account and checkpoint path. Resume rejects an unknown scope or
changed personalized account. A completed research checkpoint skips discovery
on resume. Completed stage messages are revalidated; the incomplete stage
restarts, with its consumed budget retained. A partly completed stage may repeat
read-only work. Required failures become `stuck`; optional curation failure
returns verified unpersonalized fallback and low confidence; budget exhaustion
remains `budget_exceeded`; policy rejection remains `policy_halt`. No writes
are exposed. The final answer is reconstructed and the validator can run again
on resume; final validation is not durably checkpointed. No episodic write is
performed on resume, avoiding duplicate episode persistence at the cost of
omitting an episode if a run was interrupted before the initial memory write.

## 4. Final rendering, validation and memory

The supervisor uses only selected matches from accepted typed stage messages.
The deterministic renderer never invents a recording or event; it explicitly
states counts, incomplete stages, personalization limitations and the fact that
no playlist was saved. Matching-only partial evidence can be rendered when
curation has not completed, but no unsupported personalization claim is made.
A `validator.Evidence` object is reconstructed from exactly those selected
verified pairs and passed to the existing bounded final-answer validator. Its
historical revision callback returns the original deterministic rendering.
Independent hard-evidence checks remain enforced even when the model judge is
disabled. The validator's failure policy and revision cap are preserved, but
its calls are outside the specialist decision budget (as is final memory
summarization). These bounded post-processing operations should be included in
latency/model-call evaluation. This is not a full global inference-token cap.

The final response, not raw provider payloads, enters session history. Session
evidence is populated for later recall. Session-only constraints are observed
before routing; private turns never create ensemble checkpoints. Only a new,
answered, validator-passed turn can be sent to the existing episodic memory
writer. Resume, failure, disabled/unavailable validation and private sessions
do not write an episode through the supervisor.

## 5. OpenAI opt-in

Use the configured local Ollama model for both specialist loops by default.
`OLLAMA_NUM_CTX=16384` on the client matches two 16K context slots on the
server. Existing `LLM.chat` supplies `num_ctx` per request. The DAG is sequential
because later stages depend on earlier evidence. A single 32K context does not
replace two concurrently available slots, and specialist prompts are compact;
benchmark before allocating more context than needed.

Optional public final-answer judge:

```bash
uv run python src/code/encore.py --disable episodic --ensemble-judge openai \
  --max-steps 35 --max-tool-calls 35 \
  "Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording."
```

Configure `OPENAI_API_KEY` and `OPENAI_MODEL`. `--ensemble-judge openai` is
rejected with `--local-only`, `--disable validator`, `--disable multi_agent`,
`--deep`, offline mode, personalized requests, session-private requests, or
enabled episodic memory. Existing public general-purpose `--deep` remains on
the original single-agent route. There is no automatic paid fallback.
The judge receives a canonical date/count/genre request and derived public
verified pairs, not raw prompt, previous conversation, account data or memory.
The existing OpenAI client is used only for validator generation. Calls and
latency are traced and `used_openai` reflects attempted judge generation; the
existing client does not expose commercial token/cost telemetry, so do not claim
measured OpenAI dollar cost from these traces. This path was tested with a
mock, not a live commercial request. No OpenAI API calls were made during
package testing. Keep the required evaluation local-only.

## 6. Trace fields and admin

New launcher emits standard `llm_call`, `tool_call`, `ollama_metrics`,
`route`, `plan`, `plan_update`, `agent_msg`, `agent_step`, `checkpoint`,
`resume`, `pipeline_outcome`, `validator_*` and `turn_result` where applicable.
Specialist/adapter events use the pipeline run ID, plus agent/stage. Existing
provider traces still use the enclosing session trace ID and file, not the
pipeline run ID. The trace file remains one file per session; a resume creates
a new session trace with the same pipeline run ID on its scoped events. No raw
listening history or account arguments are emitted by the pipeline. The current
turn's tool log contains minimal success/category metadata; completed prior
stage tool logs are not replayed. `--json` includes total persisted logical
read count, total stage decisions, completed stage names, run ID, architecture,
resume flag, judge and OpenAI usage. Existing harness aggregation still needs
6D work, including provider/session ID correlation and resume-spanning metrics.

```bash
uv run python src/code/encore.py --memory
uv run python src/code/encore.py --forget
```

The new admin path previews both recall memory and checkpoint counts. Explicit
`yes` deletes the configured user's recall records and selected checkpoint
runs (cascading stage rows); the playlist creation safety ledger and other
users are preserved. Both databases are independent; partial deletion is
reported explicitly, not claimed atomic. Stop other processes first. The
original `agent.py --forget` does not cover the new DB, so use `encore.py` for
checkpoint-aware administration. Custom checkpoint paths require selection
with `--checkpoint-db`. This is logical deletion, not forensic erasure.
Traces, backups, other custom DBs and remote account data are not deleted.

## 7. Tests and acceptance gates

```bash
uv run pytest -q tests/test_ensemble_pipeline.py \
    tests/test_ensemble_specialists.py tests/test_ensemble_supervisor.py -rs
uv run pytest -q
```

Actual package-environment result: **35 passed, 9 skipped** (Python 3.13.5,
Pydantic 2.13.5, pytest 9.0.2). The user repository requires Python >=3.14;
that target runtime was not available for this run. Six existing 6B integration
tests and three new real-module integration tests skipped because the container
cannot clone the full repository and lacks its baseline modules. The tested
supervisor adapter uses explicit doubles for the baseline execution, validator,
episodic and LLM contracts; this does not establish live correctness. The real
module tests run on a complete checkout. Targeted acceptance expectation is 44
passing tests if the skipped dependencies are available and compatible; this
is an expectation, not an observed result. The full existing suite, actual
MCP/Ollama calls, CLI process kill/resume and live OpenAI judge are unverified.
The earlier 6A subprocess-kill regression does execute a real process kill with
synthetic agents and continues to pass.

Next acceptance steps: run the targeted/full regression; run the three golden
local-only prompts; compare `--disable multi_agent`; capture an actual CLI
interruption/resume trace; verify `--forget` against isolated memory and
checkpoints; update evaluation harness for paired local multi-agent vs strongest
single-agent runs. Keep the milestone checklist unchecked until evidence exists.

The course roadmap documents restrictions on AI-generated project code. Confirm
that this assistance is permitted before incorporating it into a graded submission.
