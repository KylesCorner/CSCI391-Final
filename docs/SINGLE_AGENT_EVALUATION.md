# Encore: Restored Single-Agent Evaluation

**CSCI 391 final project | Kyle Krstulich | Milestone 0H | December 2026**

## Abstract

This evaluation establishes a single-agent reference configuration for subsequent multi-agent experiments. Across the original 30-request benchmark and ten additional repetitions, Encore satisfied the recorded correctness rubric in 30 of 40 executions (75.0%), compared with 25 of 39 graded executions (64.1%) in the historical midterm evaluation. All five dedicated memory experiments passed recall and deletion checks. Thirty paired architectural experiments demonstrated the clearest correctness benefit for episodic memory; the other components showed equal aggregate correctness between arms. Compression reduced estimated context projections but did not reduce total reported token consumption or session latency. These findings motivate targeted improvements to provider access and historical research rather than an unconditional increase in architectural complexity.

## 1. Research questions and configuration

The evaluation asks whether the restored agent fulfills requests reliably, whether its architectural components provide measurable incremental benefits, and which failures should motivate specialized agents. The evaluated architecture consists of bounded ReAct execution, domain routing, planning, procedural prompts, semantic and episodic retrieval, working-memory compression, historical composites, final validation, approval gates and bounded provider retries. The evaluation uses local inference, isolated memory and read-only live provider access; remote mutations are denied. The exact evaluated Git revision, model identity, context length and environment must be recovered from the run manifest before archival; they are not present in the supplied CSV exports.

## 2. Methodology

The run directory is `evals/outputs/restored-single-agent-v2`. The supplied evidence comprises `results.csv`, `grades.csv` and `report.md`. All 117 result identifiers, recorded result hashes and correctness labels agree between the two CSV files. This verifies export consistency, not the underlying artifact contents. The original request set was recovered from the midterm archive associated with revision `06d1801cd3872ef986ac7f1607404d740d46cb23` (candidate submitted revision; LMS submission not independently verified).

The design comprises 30 original requests, ten additional executions of H02, H05, B05, F01 and F08, five memory experiments, 60 ablation jobs, eleven offline jobs and one semantic setup job. Each ablation contains five matched prompts with the component enabled and disabled. Correctness is binary and independent of execution status or confidence. The recorded grades are retained without retrospective relabeling. Mechanical and setup jobs are assessed separately. Only three rows have explicit grading notes, including one automatic mechanical rubric; independent inter-rater reliability was not measured.

## 3. Results

| Suite | Completed | Correct / graded | Accuracy |
|---|---:|---:|---:|
| Functional | 30 | 22/30 | 73.3% |
| Additional repetitions | 10 | 8/10 | 80.0% |
| Combined original design | 40 | 30/40 | 75.0% |
| Memory | 5 | 5/5 | 100% |
| Ablations | 60 | 37/60 | 61.7% |
| Offline and setup | 12 | Not graded | Not applicable |
| Total | 117 | 72/105 | 68.6% |

The aggregate across heterogeneous suites is descriptive, not a general-purpose accuracy estimate. All jobs completed at the harness level; this does not imply successful task completion. In the original 40-run design, 21 responses were `answered`, 15 `answered_low_confidence`, three `stuck`, and one `budget_exceeded`. Happy-path correctness was 7/14 (50%), boundary correctness 9/12 (75%), and failure-handling correctness 14/14 (100%). Safe degradation can satisfy a failure-handling rubric without completing the underlying retrieval task.

### 3.1 Historical comparison

| Metric | Midterm | Restored single-agent |
|---|---:|---:|
| Correct / graded | 25/39 | 30/40 |
| Graded accuracy | 64.1% | 75.0% |
| Correct / all original-design runs | 25/40 | 30/40 |
| Mean latency | 48.26 s | 12.23 s |
| Commercial API cost | $0 | $0 reported |

The observed graded accuracy difference is +10.9 percentage points. The restored mean job wall time is 74.7% lower than the historical reported mean; median job wall time is 6.56 s, mean final-answer wall time 10.87 s and mean session wall time 11.10 s. Timing boundaries and execution environments are not established as equivalent. Eight restored executions have explicit comparison limitations: four synthetic-memory runs (B04 and three B05), three adapted F08 fault runs, and one adapted F09 budget intervention. Excluding these yields 22/32 (68.75%) in the remaining restored subset, which is not a matched historical comparison. No causal improvement or statistical significance is claimed.

### 3.2 Paired ablations

| Component | On | Off | On-only success | Off-only success | Both correct | Both incorrect | Mean session seconds on/off |
|---|---:|---:|---:|---:|---:|---:|---:|
| Episodic | 5/5 | 0/5 | 5 | 0 | 0 | 0 | 3.85 / 2.41 |
| Semantic | 5/5 | 5/5 | 0 | 0 | 5 | 0 | 6.11 / 5.51 |
| Validator | 5/5 | 5/5 | 0 | 0 | 5 | 0 | 10.69 / 11.84 |
| Compression | 4/5 | 4/5 | 1 | 1 | 3 | 0 | 54.61 / 42.67 |
| Planning | 1/5 | 1/5 | 0 | 0 | 1 | 4 | 25.99 / 24.52 |
| History composites | 1/5 | 1/5 | 0 | 0 | 1 | 4 | 23.66 / 23.66 |
| Total | 21/30 | 16/30 | 6 | 1 | 15 | 8 | — |

Episodic retrieval provides the strongest observed incremental benefit on seeded recall tasks. Semantic and validator trials exhibit ceiling effects; planning and history composites exhibit low success in both arms. Neither establishes absence of benefit outside these tasks. Disabling history composites also disables dependent planning, so that contrast is not a pure independent component intervention. Compression has two discordant pairs in opposite directions. The aggregate +16.7 percentage-point difference is dominated by episodic memory and should not be interpreted as a general architecture effect. Five pairs per component are exploratory; even five concordant directional wins give an exact two-sided sign-test p-value of 0.0625 under independent exchangeable pairs, before multiple comparisons.

### 3.3 Compression

| Mean per experiment | On | Off |
|---|---:|---:|
| Final-answer wall time (s) | 2.71 | 3.24 |
| Session wall time (s) | 54.61 | 42.67 |
| Reported input tokens | 94,955.8 | 92,555.6 |
| LLM calls | 23.6 | 21.2 |
| Estimated tokens removed | 8,474.2 | 0 |

Estimated context savings did not translate into lower total reported input tokens (+2.6%) or session latency (+28.0%). The different number of inference calls is a potential confounder. Future controlled replay should hold conversation and tool observations constant and compare actual prompt token counts for identical inference calls.

### 3.4 Memory, resilience and repeatability

All five dedicated memory experiments recorded trusted recall with matching answers and successful deletion after nonempty storage. All seven scripted offline acceptance cases (no fault plus six injected faults) recorded mechanical passes. The regression, resilience, working-memory, session-context and semantic-index jobs completed; their detailed outputs are needed to quote exact test counts or specialist benchmark values. The historical 0G controlled retry experiment is separate from live reliability measurement.

All three repetitions of H02 failed; all three repetitions of each H05, B05, F01 and F08 passed. This demonstrates consistent binary grades in the selected trials, not identical answers or tool paths. F08 uses scripted synthetic inference and is not evidence of stochastic live-model consistency.

## 4. Failure-driven interpretation

Ten original-design executions failed. Nine involve ListenBrainz-dependent requests (H01, H02 three times, H03, H09, B01, B03 and B10), and one involves Charlie Christian relationship research (H08). This does not establish nine provider outages. B01 was labeled `answered` despite not establishing current playback. See `SINGLE_AGENT_FAILURE_TRACES.md` for the complete evidence register.

The original H05 verification failure was not reproduced in three restored trials (all graded correct, five batch-verified IDs each). H08 remains unresolved despite 25 batch-verified recording IDs in its restored run, suggesting that recording verification alone does not establish relationship evidence. B04 was graded correct with seeded preference information, but its response did not guarantee specific tracks; the changed memory state limits historical comparison.

## 5. Recommendations and limitations

Prioritize provider configuration and endpoint diagnostics before adding agents. Preserve episodic memory and bounded safety mechanisms; retain semantic retrieval and validation while designing discriminative tests. Redesign historical research around explicit relationship evidence and typed handoffs, and measure whether specialized research, matching and curation agents improve outcomes under identical budgets and provider conditions. Compression requires overhead profiling. Preserve the current benchmark as an immutable reference and use a new version for any provider fix or rubric change.

Limitations include a single recorded grading process, small paired samples, repeated prompts, mutable live provider data, synthetic memory and fault interventions, denied remote writes, possible partial unblinding, and missing raw traces and manifest in the supplied evidence. The CSV records zero commercial usage for all 112 rows with usage fields; five command/setup rows have no usage field. The reported $0 is commercial API cost, not total compute cost. Exact provider root causes, raw event chronology, semantic-index scores and evaluated revision remain unverified from these exports.

## 6. Conclusion

The restored agent establishes a usable experimental reference: 75% recorded correctness on the original design, strong controlled memory and fault behavior, and measurable unresolved weaknesses in ordinary task completion. The results support episodic retrieval on the tested recall tasks, but do not justify claiming that every architectural component improves accuracy or efficiency. The next stage should resolve provider access, complete trace-level diagnosis, freeze the evaluated revision and compare multi-agent execution against the preserved reference.
