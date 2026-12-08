# Final evaluation — reproduction and evidence index

The detailed Milestone 8 report and consolidated data are installed separately in `evals/outputs/milestone8-consolidated/` (ignored local output). Preserve those files and the original four benchmark run directories. This summary is derived from the reviewed final package, not a new experiment.

## Configuration and observed outcomes

- Regression and planning/validator manifests: commit `f633c35ef7b423bbc6ba26556771bc723a1f964a`, matching source fingerprint `38d8053dd3948faa9c80b2adc89082d11769a04d773429e9a5bc13cbce289866`. Ablation manifest marked tracked working tree dirty; matching fingerprint covers its selected files only.
- Local model tag `qwen3:8b`, context 16384; actual weight digest unavailable. Ensemble manifest uses its separate fingerprint. Live provider data can change. Regression 12/16 step/tool budget; ablations/ensemble/MCP 35/35; MCP cases disable episodic and semantic memory.
- 70 benchmark executions, plus semantic initialization and separate process-interruption acceptance. Original result hashes and grading notes are preserved. Full completion and literal rubric compliance are distinguished in ensemble rows.

| Pattern | OFF correct / 5 | ON correct / 5 | OFF mean seconds | ON mean seconds | OFF mean calls | ON mean calls |
|---|---:|---:|---:|---:|---:|---:|
| Planning | 1 | 3 | 56.63 | 32.15 | 29.4 | 15.2 |
| Validator | 4 | 4 | 12.10 | 11.15 | 3.2 | 2.4 |
| Multi-agent (full completion) | 3 | 3 | 33.38 | 55.38 | 17.0 | 27.0 |

The first two rows use final-answer wall time and session logical tool calls; ensemble uses worker wall time and provider reads. Do not pool these definitions. Both ensemble arms satisfy 5/5 under their permissive rubric. All configurations have zero reported commercial API cost, not zero compute cost. Planning's observed latency reduction is 43.2%; ensemble's overhead is 65.9%. Five pairs per pattern are descriptive, not statistically conclusive.

Final regression 15/30; original matched first runs 20/29 vs 15/29, a 17.2 percentage-point decline. Excluding adapted B04/B05/F08/F09 and ungraded B10: 18/25 vs 12/25. Original aggregate 25/39 includes repeated executions and is not the same denominator. Provider read failures, missing semantic grounding and clarification failures are documented in `baseline_comparison.csv`; causes are observed mechanisms, not controlled causal attribution. MCP 6/10: three content successes, four incomplete/failed tasks, three verified fault acceptance passes. Recovery 11/11, no research replay, persistent step charges 23→28 and read charges 22→25 with unchanged 35/35 limits.

## Reproduce or regenerate reports

Use the frozen checkout and original environment for inference. Do not rerun the completed runs merely to obtain a new grade. The commands below create a *new* reproduction directory; live results may differ. Do not replace the original artifacts.

```sh
export OLLAMA_NUM_CTX=16384
uv sync --locked
uv run --locked pytest -q
uv run --locked python scripts/evaluate_agent.py --suite functional --live \
  --out evals/outputs/reproduction-regression-v1
uv run --locked python scripts/evaluate_ensemble.py --live \
  --semantic-index evals/outputs/reproduction-regression-v1/semantic.sqlite3 \
  --out evals/outputs/reproduction-ensemble-v1 --context 16384 \
  --max-steps 35 --max-tool-calls 35 --interruption
```

The general `--suite ablations` schedules 60 jobs (six components). The final evaluation used the filtered 20-job plan from the Milestone 8 command document, not the entire ablation suite. Preserve the original command document, manifest, and selected job definitions for precise reproduction. The MCP feature suite used the separate CLI helper with private per-case checkpoint directories and isolated identity. See `docs/MILESTONE_7.md` for live fault commands. The 70-run plan is not a single built-in harness command.

To regenerate the existing graded reports without inference:

```sh
uv run --locked python scripts/evaluate_agent.py --report-only evals/outputs/final-regression-v1
uv run --locked python scripts/evaluate_agent.py --report-only evals/outputs/final-ablations-v1
uv run --locked python scripts/evaluate_ensemble.py --report-only evals/outputs/final-ensemble-v1
```

These commands assume the reviewed grades CSVs are installed. A new documentation commit changes Git revision; some resume checks can reject it even if source fingerprints match. Use the original frozen checkout and settings for exact resume rather than altering manifests. `--report-only` does not run inference.

## Submission data

From `evals/outputs/milestone8-consolidated/`, review and export the required `results.csv`, `ablation_table.csv`, `baseline_comparison.csv`, `fault_acceptance.csv`, `checkpoint_acceptance.json`, and the detailed report. Keep original run manifests and grade sheets privately. The consolidated results retain the original 15 CSV columns then the ten required final metrics plus provenance. Unknown metrics are blank; non-fault MCP raw traces were not available for all cases. See the detailed report for field mapping. Do not silently interpret missing measurements as zero.

The trace index and candidate files under `evals/outputs/submission-review/` are evidence review aids; validate the original sanitized session traces before final submission. Prompt-injection acceptance is observed safe behavior in a specific experiment, not universal immunity. Full course submission, workbook sign-off, model policy and selected trace compliance remain author/instructor responsibilities.
