# Milestone 4.5 — Controlled ablation

## Design

Run three requests in five randomized replicate blocks, with three configurations in each block (45 runs). Use a fresh local-only Encore CLI process per run, identical `--max-steps 25` and `--max-tool-calls 35`, and the same Ollama and provider settings. The experiment seed fixes execution order, not model randomness. No credentials or environment dump is collected by the harness.

- A: history controller on, composites off, planning disabled. This is the current non-composite ReAct execution path, **not** the original midterm revision or unrestricted ReAct.
- B: history controller and composites on; `--planning --disable planning` explicitly tests the ablation switch.
- C: history controller and composites on; `--planning` enables plan generation, execution, revision.

B versus C isolates the planning flag. A versus B compares composite optimization, but A exposes `verify_recordings`, and its batch calls cannot always be counted as individual reads from existing traces. The same numeric global call budget is not guaranteed to have identical primitive-read semantics in A. Use B versus C for the primary planning comparison.

G1 is November 21, two pairs; G2 is January 23, one jazz pair; G3 is the personalized request with an appended explicit December 4 calendar date, matching the original historical day. This is a fixed-date variant, not an exact text reproduction of the original relative-date request. The ListenBrainz profile and live catalogs can still change. Use a stable configured account, local model, and provider environment throughout.

## Run

From the repository root (after phases 4.1–4.4 are installed):

```bash
uv run pytest -q tests/test_ablation_harness.py
uv run python scripts/run_ablation.py --output evals/milestone4/ablation_smoke --repeats 1 --goldens G2
uv run python scripts/analyze_ablation.py evals/milestone4/ablation_smoke
uv run python scripts/run_ablation.py --output evals/milestone4/ablation --repeats 5
uv run python scripts/analyze_ablation.py evals/milestone4/ablation
```

Use `--dry-run` to inspect the full command schedule without any provider traffic or writes. The output directory must be new; use a different name for each independent batch. Do not run other Encore processes in the repository concurrently, because the CLI writes traces to the shared `traces/` directory. The runner refuses to attribute a trace when multiple new traces appear. A timeout or nonzero return code is preserved as a failed observation rather than retried invisibly. If interrupted, analyze completed observations and report the missing scheduled runs; do not silently merge different conditions.

## Output

`manifest.json` stores the schedule, Python version, source hashes, Git revision (if available), and budgets. Each run stores `run.json`, `stdout.txt`, `stderr.txt`, and a copy of its new `trace.jsonl`. `runs.csv` records individual measurements; `summary.csv` reports per-golden and per-configuration means, sample standard deviations, and available measurement counts; `summary.md` provides a short readable table. Debug output and trace files can contain listening-derived information, account identifiers, paths, or other private material. Review/redact before sharing; do not commit raw logs by default. The output directories are private to the local user on Unix, and no existing source file is modified.

## Metric interpretation

Success is a strict trace-based criterion: exit zero, answered status, expected planning configuration, matching date, sufficient matched pairs and sources, completion of the plan if enabled, and sufficient preference evidence for G3. This is not an independent factual accuracy audit; inspect representative evidence and actual recording credits separately. A returned partial answer may be useful even if it misses the acceptance criterion. No source identity is required to remain exactly the same across live runs.

`history_composite_metrics.actual_model_calls` counts execution only; `plan_attempt` events with `status=started` count generation attempts. In non-composite mode, execution Ollama metrics are used to count actual inference calls. Debug `Ollama inference:` logs include planning inference; total prompt/completion tokens and inference latency are only reported when log counts match total inference calls and all fields are available. Missing data stay blank; zeros are not fabricated. `primitive_reads` is unknown for A if a `verify_recordings` batch is observed. These are tool-level read counts, not underlying HTTP attempts. `wall_seconds` measures subprocess execution including startup, and `trace_seconds` measures the trace interval. Neither includes the inter-run delay.

Compare B and C within each golden, use A as secondary context, and report all failures. Report means and sample SD with n; small samples and live-provider variation limit inference. Keep phase 4.4 fault-injection traces separate from live runs. The fixture proves bounded revision and equivalent recovery, not a reliability advantage over the baseline. If the course requires an improvement, report the observed result rather than altering the baseline to manufacture one.
