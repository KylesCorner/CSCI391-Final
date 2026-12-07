# Milestone 6D — Ensemble acceptance and paired ablation

This increment adds an independent evaluation driver, preserving the existing
`evaluate_agent.py`, original 30-request manifest, 0H results, and production
code from 6A–6C. The 6E reconciliation package includes this driver and the updated benchmark cases; use the merged master plus 6E. The driver directly
constructs the same `Supervisor` used by `encore.py` with ensemble enabled or
disabled; it does not invoke the CLI parser in the paired worker. CLI smoke
checks remain part of acceptance.

## 1. Regression and CLI smoke gates

```bash
uv run pytest -q tests/test_ensemble_pipeline.py \
  tests/test_ensemble_specialists.py tests/test_ensemble_supervisor.py \
  tests/test_ensemble_evaluation.py -rs
uv run pytest -q
uv run python src/code/encore.py --help
```

Local archive test result: 44 passed, 10 skipped under Python 3.13.5. The
existing nine integration skips and one new normalization test skip require
baseline source modules unavailable in the archive-only execution environment.
Expected targeted count on the full checkout is 54 passing if compatible; not
an observed result. The full repository requires Python >=3.14. No live Ollama,
MCP, ListenBrainz or OpenAI requests were made during package testing.

Run the two public golden requests and the personalized golden request using
`encore.py --local-only --debug --max-steps 35 --max-tool-calls 35`. Verify actual
model-selected actions in both specialist stages, verified dates and recording
credits, checkpoint events, and explicit limitations. The existence of an
`agent_model_call` fallback does not demonstrate successful model selection.

## 2. Controlled pair experiment

First finish and preserve the 0H single-agent baseline. Use its semantic index
snapshot (not your personal index) for both arms. Keep Ollama model weights,
server configuration and context fixed for all jobs; two 16K parallel slots
are fine, but jobs run sequentially. Set `OLLAMA_NUM_CTX=16384` in your normal
client configuration; the harness sets the same context explicitly for workers.

```bash
uv run python scripts/evaluate_ensemble.py --live \
  --semantic-index evals/outputs/restored-single-agent-v2/semantic.sqlite3 \
  --out evals/outputs/ensemble-6e-v1 \
  --context 16384 --max-steps 35 --max-tool-calls 35 \
  --interruption
```

Five predeclared cases × two arms = ten paired jobs. In the 6E case revision E03 fixes the personalized golden request's date to November 21 and explicitly asks for three tracks, so the expanded ten-track default does not silently change the expected count. This is a targeted adaptation, not the original relative-date golden request. Run the original golden separately during CLI acceptance. E04 and E05 test boundary/shortfall behavior. Use
`--repeats 3` for 30 jobs if time permits; freeze repetitions before running.
Order alternates by case and repeat. Both configurations use local validation,
semantic and episodic memory, compression, and provider retries. Each job gets
fresh isolated memory, a copy of the supplied semantic index, and private
checkpoints. The single-agent uses dynamic planning and composites; ensemble
uses a fixed DAG and downstream preference ranking (not preference-guided discovery), so the comparison is an
architectural system comparison, not a pure isolation of agent count. If no
semantic index is available, `--without-semantic` explicitly disables it in
both arms; label that configuration as reduced, not the strongest baseline.

Provider reads are live; the user-specific top-artist request reads the configured
ListenBrainz account. Remote writes are denied by approval and a read-only
transport override. Cloud is disabled (`allow_cloud=False`, local judge, empty
OpenAI key). The model configuration fingerprint detects changes in selected
environment settings, not model weight changes or provider drift. Do not change
server settings during a run. The semantic snapshot is made with SQLite backup.
The harness does not write to the personal memory DB or production checkpoint DB.
Outputs include answers, preference-derived results and traces; keep them private.
Use the ignored `evals/outputs/` directory and private 0700 permissions.

Resume a run without repeating recorded outcomes:

```bash
uv run python scripts/evaluate_ensemble.py --live \
  --resume evals/outputs/ensemble-6e-v1 --interruption
```

Manifest pins source file hashes, case list, budgets and selected model/account
configuration hash. Resume uses saved settings; don't pass new budget flags.
Completed jobs (including low confidence, infrastructure errors and timeouts)
are not retried. If the evaluator itself stopped mid-job without a recorded
outcome, the previous attempt is moved to `abandoned_attempts/`, and a fresh
isolated attempt runs. This is evaluation-job resumption, distinct from the
agent's stage resumption. No automatic selection of favorable answers.

## 3. Interruption acceptance

`--interruption` runs an additional public E02 ensemble job in a separate
subprocess. It waits for a real matching-stage `agent_step` act boundary, after
the shared tool charge has committed and before dispatch. The worker deliberately
pauses there, the parent sends SIGKILL to its process group, and a fresh worker
calls `Supervisor.resume` on the exact run ID. The test records both trace paths,
checks unchanged research message bytes, accepted checkpoint receipt, no
research replay, preserved budgets/charges, matching completion and process exit.
See `interruption/acceptance.json`. This is a controlled live interruption at a
known boundary, not a random failure during provider I/O. It verifies the same
supervisor used by `--resume`, not the CLI itself. If no eligible matching action
is reached (e.g. provider unavailable), acceptance fails; no fake success.

For CLI-specific evidence use a separate private checkpoint directory and
manually interrupt a live run after research is checkpointed. Resume with the
printed ID and the same `--checkpoint-db`, account and settings:

```bash
uv run python src/code/encore.py --local-only --debug --resume RUN_ID
```

The default DB is used in this example. If the initial run used a custom DB,
include the same `--checkpoint-db` argument. Never use evaluation run IDs with
personal memory administration. Checkpoint deletion tests are in 6C.

## 4. Manual grading and reports

Files:

- `manifest.json`: frozen plan/settings/source fingerprint
- `jobs/<id>/result.json`: final answer, sources, observed tools and measurements
- `jobs/<id>/traces/*.jsonl`: actual trace evidence
- `results.csv`: execution/measurement table
- `grades.csv`: manual correctness and notes (initially blank)
- `paired.json`: ensemble minus single-agent deltas for completed pairs
- `summary.json`, `report.md`: descriptive results
- `interruption/acceptance.json`: controlled interruption checks

Grade each completed answer using its predeclared expectation and trace evidence.
Use `1` for correct, `0` for incorrect, blank for ungraded. A justified limitation
can be correct for a boundary case where the expectation explicitly allows it;
record the justification. A happy-path shortfall is not automatically correct.
Check actual Wikipedia biography date, MusicBrainz artist credits and recording
MBID, duplicate handling, and preference evidence. Cite exact trace files/line
numbers in `notes`. Status and confidence are not ground truth. Do not grade a
process failure as if it had an answer. Report infrastructure failures separately.
The report excludes incomplete pairs from paired deltas and counts graded pairs
separately. The sample is small; report individual cases and avoid statistical
claims of superiority. A negative result is valid.

```bash
uv run python scripts/evaluate_ensemble.py \
  --report-only evals/outputs/ensemble-6e-v1
```

Report-only needs no model/provider call and preserves manual grades. Do not edit
`result.json` to improve outcomes. `provider_reads` is a count of expanded
single-agent tool operations (excluding final_answer and consult_openai) or
persisted ensemble dispatched-read charges, not HTTP request counts; hidden
provider retries and batch internals differ. Model calls are metered at the
outer `generate`/`chat` boundary, avoiding nested double-counting; reported
tokens exclude embedding requests and may be missing on failures (see
`token_metrics_calls`). Wall time includes job initialization and finalization,
not just inference. Step definitions differ between ReAct and pipeline decisions.
All primary jobs are local-only, so commercial inference cost is zero; that
excludes hardware/electricity cost. OpenAI validation belongs to a separate,
opt-in experiment; 6C has no measured commercial token-cost telemetry.

## 5. Remaining rubric work

This is an additive acceptance/evaluation package, not evidence that the live
experiment passed. The full 0H/30-request comparison, 10 new MCP feature cases,
MCP crash/injection demonstrations, other pattern ablations, legacy `results.csv`
column alignment, and final workbook/presentation are still Milestones 7–9.
The targeted 6D harness does not merge with the original evaluation CSV format.
Do not mark rubric items complete until live evidence is collected. The course
roadmap states restrictions on AI-generated project code; confirm permissible
assistance with the instructor before submitting.
