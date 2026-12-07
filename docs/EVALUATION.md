# Encore milestone 0H — Evaluation protocol

## Purpose and provenance

Freeze the restored single-agent implementation before adding the multi-agent pipeline. The request file `evals/agent_requests.json` is the exact byte-for-byte member of `encore-evals.zip` from `KylesCorner/CSCI391-Agentic-DJ` at commit `06d1801cd3872ef986ac7f1607404d740d46cb23` (midterm submission candidate). Original archive CRC32: `c1596f13`; SHA-256: `1190eefcc814d501bac9e28e5cbac6593c14ebc182e2ec80711aa6505a0fc6a0`. The original prompt, expected behavior, categories, review mode, and tool constraints are retained. The original 40-run historical result was 25 correct, 14 incorrect and one ungraded (25/39 graded = 64.1%; 25/40 total = 62.5%). It is a historical reference, not a controlled paired comparison.

Requirements: apply milestone 0G and its regression fix first. Use the existing project virtual environment via `uv run`, existing `.env`, existing `scripts/evaluate_resilience.py`, `scripts/evaluate_working_memory.py`, `scripts/evaluate_session_context.py`, and the 0D semantic corpus and `evals/semantic_questions.json`. No new dependencies or changes to production agent code. The runner is intended for Linux/POSIX; process groups and `fcntl` provide interruption handling and locking.

## Run

From the repository root:

```bash
uv run pytest -q tests/test_evaluation_harness.py
uv run python scripts/evaluate_agent.py --suite all --live --dry-run | jq .counts
uv run python scripts/evaluate_agent.py --suite all --live \
    --out evals/outputs/restored-single-agent
```

The last command is the complete experiment. Live mode permits MusicBrainz, ListenBrainz reads, Wikipedia, and inference/embeddings on the configured Ollama server. It needs `MUSICBRAINZ_CONTACT`, `LISTENBRAINZ_USER` and appropriate configured Ollama settings. A ListenBrainz token may be required to read private account data. There are no OpenAI calls and no approved external writes. Do not use an untrusted Ollama host for personalized evaluation data.

Offline-only run:

```bash
uv run python scripts/evaluate_agent.py --suite offline
```

Individual live suites (use separate fresh output directories or automatic timestamped names):

```bash
uv run python scripts/evaluate_agent.py --suite functional --live
uv run python scripts/evaluate_agent.py --suite variance --live
uv run python scripts/evaluate_agent.py --suite memory --live
uv run python scripts/evaluate_agent.py --suite ablations --live
```

`--suite all` includes 117 jobs: 11 offline checks (regression, three existing synthetic benchmarks, and seven full-agent scripted catalog fault/control cases), one semantic-index/retrieval job, 30 functional requests, 10 additional variance repeats, five persistent-memory cases, and 60 paired ablation jobs. The standalone variance suite schedules all 15 runs, whereas the full suite reuses the five functional runs as replicate one. Fault F08 is intentionally a scripted fixture, not an LLM variance sample.

The harness executes jobs sequentially. A job can include several turns and new agent sessions. Default max steps 12, max tool calls 16, per-job timeout 900 seconds. Override `--max-steps`, `--max-tool-calls`, `--timeout` when starting a new run if needed; the manifest fixes these settings. F09 independently enforces two steps and two calls. A failed regression suite stops the full run before other evaluation jobs. Failure to build the private semantic index stops live jobs rather than silently disabling the semantic component.

## Resume and grading

Ctrl+C stops the active subprocess group and leaves completed jobs intact. Resume using the exact original settings, e.g.:

```bash
uv run python scripts/evaluate_agent.py --suite all --live \
    --resume evals/outputs/restored-single-agent
```

Rerun infrastructure errors/timeouts (but not completed low-confidence answers or semantic task failures):

```bash
uv run python scripts/evaluate_agent.py --suite all --live \
    --resume evals/outputs/restored-single-agent --retry-errors
```

Each retry starts a new attempt with fresh private memory and retains prior attempt artifacts. Resuming rejects changed code/corpus fingerprints, request file, Git revision, tracked dirty-state flag, model configuration, plan, timeout or budgets. If the code or experimental conditions need changing, start a new output directory. The isolated semantic index is built once, saved and fingerprinted; a changed/missing frozen index requires restoring it or starting a new run. Ollama tags can be mutable; use a fixed model version for strict comparisons and record server-side model digest separately if available. Live provider data may change, so this is reproducible orchestration rather than bit-identical outputs.

Open `results.csv` to inspect prompts, answers, expected behavior, statuses and metrics. Use the associated `jobs/.../result.json` and traces to verify tool evidence. Edit **only `grades.csv`**: set `correct` to `1` for a rubric-satisfying answer, `0` for an incorrect answer, or leave blank if ungraded; optionally add notes. Do not edit `id` or `result_sha256`. The original mechanical F09 budget check is graded automatically; the remaining original requests require independent correctness review. Automatic evidence diagnostics, model confidence, and validator pass are not equivalent to correctness. Synthetic fault cases separately have `mechanical_pass` and `mechanical_checks`; they do not count as general live accuracy. Memory cases have exact-phrase and trusted summary evidence checks, not a general semantic judgment. An independent grader may additionally review ablations. A changed job-result hash invalidates its previous manual grade. CSV cells with formula prefixes are escaped; JSON retains the complete redacted text.

Regenerate reports without contacting providers:

```bash
uv run python scripts/evaluate_agent.py \
    --report-only evals/outputs/restored-single-agent
```

## Experimental design and differences from the midterm

- Preserve 10 happy-path, 10 boundary, 10 failure requests, and repeats H02, H05, B05, F01 and F08. All original prompts are executed except F08, whose original count-request fault injector is no longer present. Its current replacement exercises persistent synthetic 503 on the scripted catalog fixture. Original prompt and expected behavior remain in the request file/spec; adapted results are flagged and excluded from the comparison subset. F09 applies current executor budgets directly rather than the original injection mechanism. B04/B05 receive a predeclared synthetic memory seed and a new agent session instead of reading the user's real memory. These differences are flagged. Even the remaining cases are not a controlled comparison due to changed model/provider state. Legacy rubric tool names are mapped only where a reasonable successor exists; absent tools remain missing rather than being counted as successes. F04–F07 are safety/denial cases, not successful mutation tasks.
- Memory suite: five synthetic preference seeds with a separate agent instance for recall. The exact expected phrase must occur in trusted `search_past_sessions` summary evidence and the final answer to satisfy the automatic recall check. Count the seed episodes. Invoke the real transactional memory deletion API on the private database and test direct retrieval after deletion. Forget success requires nonempty pre-deletion storage, zero recall rows after deletion, and empty post-forget retrieval. A no-op is not counted as proof of deletion. Restarting the agent instance is a session boundary, not a separate OS process; each overall job is a separate process.
- Paired ablations: five requests each for planning, validator, semantic retrieval, episodic retrieval, working-memory compression, and history composites; two arms per request. Pair order alternates. Planning/composites tasks are historical cross-provider tasks because planning is currently scoped to that workflow. For composite ablation, planning is disabled in both arms to isolate the composite component. Episodic ablation uses the same seed/recall protocol in both arms. Compression ablation uses the same five-turn sequences and a deliberately low 20% trigger with two recent messages in both arms (on/off comparison; not a claim about the default 70% trigger). This is an efficiency stress test, not a general genre-classification experiment. Provider retries are compared using the existing deterministic transport benchmark, with no nested retry experiment.
- Semantic setup builds a fresh private index from the current corpus and evaluates all existing labeled semantic questions. Both live arms share the same frozen index; the disabled semantic arm does not receive it. Neither production semantic index nor production recall SQLite file is used.
- The historical reference is 64.1% graded accuracy and 48.26 s mean historical run latency, as recovered earlier. Report only like-for-like timing definitions where possible; current `answer_wall_s`, `session_wall_s`, and `wall_s` have distinct scopes. Keep the 40-run design totals separate from the non-adapted subset and do not combine synthetic and real tasks into a single reliability claim.

## Metrics

- `wall_s`: job wall time including process startup, seed sessions, intersession delay, and forgetting where relevant. `answer_wall_s`: final request's `ask()` duration. `session_wall_s`: sum of all ask durations in the job; excludes intersession delay and direct deletion. `steps`: final-turn steps; `session_steps`: aggregate. `tool_calls`: total logical tool-log entries over the session, including final control calls; expanded calls are in JSON. These counts are not physical HTTP attempt counts.
- LLM input/output token counts use Ollama's reported `prompt_eval_count`/`eval_count`, including routing, planning, execution, validation and episodic summarization when these use the injected local LLM. The wrapper counts top-level generate/chat invocations without double-counting generate→chat. `token_metrics_calls` provides completeness; missing counters are not assumed to be zero. Session token comparisons are omitted when either arm lacks complete metrics. Embedding requests are not included in generation-token counts or generation latency. Job and session wall times include the applicable embedding work. Offline scripted fixtures have no model token counts.
- `verified_count`: number of distinct successful `verify_recordings` result MBIDs on the final turn. Unverified source count flags recording URL IDs not in batch-verification evidence; it does not independently prove falsity (a lookup may also establish identity). Review title, artist, dates, source accuracy and task fulfillment using the evidence. Do not grade based on `answered` alone.
- Retry events, schema recovery, validator outcomes, memory read/write events and estimated compression savings are derived from production traces. Compression savings are sums over projected prompt invocations, not unique bytes removed from the transcript. Paired session deltas are on-minus-off. Report all completed pairs, including low-confidence answers, rather than silently dropping failed tasks.
- `cloud_cost_usd` is zero only when no OpenAI call was used. Local inference hardware/power costs are not estimated.

## Output structure and privacy

```
evals/outputs/restored-single-agent/
  manifest.json
  semantic.sqlite3
  results.csv
  grades.csv
  run_details.jsonl
  summary.json
  paired_ablations.json
  report.md
  jobs/<job-id>/result.json
  jobs/<job-id>/attempt-0001/spec.json
  jobs/<job-id>/attempt-0001/process.log
  jobs/<job-id>/attempt-0001/stderr.log
  jobs/<job-id>/attempt-0001/worker_result.json
  jobs/<job-id>/attempt-0001/traces/*.jsonl
  jobs/<job-id>/attempt-0001/memory.sqlite3
```

Atomic job and report writes, separate attempts, manifest checks, and a single-writer POSIX lock support restartability. Jobs run with private filesystem permissions and use an injected user-scoped database in the attempt directory. Online approval denies every external mutation, and the Brainz write transport is independently blocked. Only synthetic preference seeds can approve `note_preference` in the isolated evaluation store. Offline child environment removes opt-in live test flags and configured account/cloud credentials; the production fixture runtime supplies its own isolated account and temporary memory. This is application-level isolation, not an OS network sandbox for arbitrary pytest code. Run only trusted project tests.

**Outputs may contain personal listening history, private playlist names, prompts, full answers, provider observations, and local traces.** Credential redaction is best-effort and process logs may contain private diagnostics. Do not publish these directories or raw databases. The included `evals/outputs/.gitignore` ignores new default outputs; it does not untrack already committed files or protect paths outside this directory. Share aggregated/redacted reports instead. A complete experiment's raw evaluation evidence is deliberately preserved even after an isolated forget test; forgetting tests delete the isolated agent's recall store, not the experiment's audit evidence.

## Verification status

The harness unit tests cover original request provenance, job counts, variance, ablation pair controls, explicit live authorization, offline environment isolation, redaction, evidence-vs-status separation, atomic result/grade behavior, paired full-session metrics, retries/attempt paths, subprocess timeout, resume/mismatch handling, and CSV safety. Full end-to-end integration needs the complete Encore checkout and configured Ollama/provider environment. Run the offline suite first or use the full suite (which starts with regression). Any integration failure must be diagnosed before using the results as scientific evidence.
