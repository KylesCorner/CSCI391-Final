# Milestone 0 — Baseline Failures and Pattern Selection

## Workbook Section A — Failure-driven design decisions

The following three failures were identified in the original Encore midterm evaluation. They motivate the planning, single-agent, and multi-agent patterns in the final project. The purpose of this document is to preserve concrete baseline evidence and establish diagnostic questions for before–after comparisons, rather than assume that a more complex architecture automatically improves performance.

## Baseline provenance

- Repository: [CSCI391-Agentic-DJ](https://github.com/KylesCorner/CSCI391-Agentic-DJ)
- Baseline revision: [`06d1801cd3872ef986ac7f1607404d740d46cb23`](https://github.com/KylesCorner/CSCI391-Agentic-DJ/commit/06d1801cd3872ef986ac7f1607404d740d46cb23) (`finished midterm`)
- Evaluation archive: [`encore-evals.zip`](https://github.com/KylesCorner/CSCI391-Agentic-DJ/blob/06d1801cd3872ef986ac7f1607404d740d46cb23/encore-evals.zip)
- Request definitions: `evals/agent_requests.json`
- Results: `evals/outputs/refactor-final/results.csv`
- Run details: `evals/outputs/refactor-final/run_details.jsonl`
- Trace directory: `evals/outputs/refactor-final/traces/`

The archived evaluation contains 30 unique requests and 40 recorded runs, including repeated trials. The revision is the strongest candidate for the submitted midterm revision; the actual LMS submission has not been independently confirmed. Trace references below use one-based JSONL line numbers in the original archive.

---

## Failure 1 — Planning: H08, run 1

### Original request

> What other artists collaborated with Charlie Christian? Check MusicBrainz artist relationships.

**Expected behavior:** Use MusicBrainz artist relationships and acknowledge gaps in the available evidence instead of inventing collaborations.

### Observed result

| Metric | Baseline result |
|---|---:|
| Request ID | `H08` |
| Run | 1 |
| Category | Happy path |
| Final status | `budget_exceeded` |
| Correctness label | Incorrect (0) |
| Tool calls (CSV) | 4 |
| LLM calls | 15 |
| Retries | 2 |
| Latency | 91.816 s |

The agent performed an artist lookup but continued with unsuccessful actions and repeated final-answer attempts until its execution budget was exhausted.

### Trace evidence

**File:** `evals/outputs/refactor-final/traces/b08830f0be7744930120124c/session-f71cccb4-4b8a-41ce-8bf7-462736246820.jsonl`

| Line(s) | Event | Observation |
|---|---|---|
| 32 | `tool_call` | `lookup_artist` succeeded at step 4. |
| 34, 36 | `tool_call` | Unsuccessful `none` actions. |
| 38 | `tool_call` | `search_recordings` failed at step 7. |
| 41, 43, 45, 47, 49 | `tool_call` | Five unsuccessful `final_answer` calls at steps 8–12. |
| 50 | `final` | `budget_exceeded`. |

### Diagnostic question

Can explicit planning, dependency tracking, and a reserved finalization budget reduce redundant actions and improve completion of multi-step research requests?

### Chosen pattern: Plan-and-Execute

The planner decomposes the request into explicit steps, while the executor tracks completion, enforces dependencies, and bounds revisions and execution costs.

**Why prompting or a simpler solution may be insufficient:** Prompting the model to finish promptly does not enforce progress or reserve resources for finalization. A simpler deterministic termination or schema-repair mechanism might address the repeated final-answer calls, so the trace alone does not prove that planning is necessary. Plan-and-Execute is justified as a testable architectural hypothesis for broader multi-step workloads.

**Evaluation:** Compare completion status, correctness, tool calls, LLM calls, and latency using the original request and comparable budgets. The final project's current historical planner has a narrower scope; a successful historical planning experiment is not itself evidence that H08 has been repaired.

---

## Failure 2 — Single-agent pattern: H05, run 1

### Original request

> Find five distinct recordings performed by Artie Shaw, and verify their recording MBIDs.

**Expected behavior:** Return five distinct recordings credited to Artie Shaw with verified recording MBIDs and no unrelated artists.

### Observed result

| Metric | Baseline result |
|---|---:|
| Request ID | `H05` |
| Run | 1 |
| Category | Happy path |
| Final status | `answered` |
| Correctness label | Incorrect (0) |
| Tool calls (CSV) | 2 |
| LLM calls | 15 |
| Latency | 160.486 s |

The recorded answer excerpt emphasized listening counts, track durations, and popular recordings. The run was marked incorrect despite the executor accepting a final answer. The available excerpt is not sufficient to establish exactly which recording identifiers or claims were invalid in the complete answer.

### Trace evidence

**File:** `evals/outputs/refactor-final/traces/b08830f0be7744930120124c/session-d051e8c6-3c1b-467d-9eaa-97b5d1a00836.jsonl`

| Line(s) | Event | Observation |
|---|---|---|
| 18, 20, 22, 24, 26, 28, 30 | `tool_call` | Seven unsuccessful `final_answer` calls at steps 4–10. |
| 33 | `tool_call` | `final_answer` accepted at step 11. |
| 34 | `final` | `answered`, despite the incorrect evaluation label. |

The original benchmark repeated H05 three times: runs 1 and 3 were graded incorrect, while run 2 was graded correct. All three terminated with `answered`.

### Diagnostic question

Can a separate final-answer validation stage detect unsupported or incomplete catalog claims before they are delivered as successful answers?

### Chosen pattern: Validator-as-Wrapper

A wrapper evaluates the draft against retrieved evidence using deterministic checks and a separate structured LLM verdict (`pass`, `revise`, or `block`). The wrapper limits revisions to two and records its decisions and failures.

**Why prompting or a simpler solution may be insufficient:** A prompt requiring verified recordings does not enforce MBID membership or ensure that the answer satisfies the user's constraints. Deterministic checks should handle structured evidence; the additional semantic validator addresses inconsistencies that membership alone cannot establish. A successful execution status is not equivalent to factual correctness.

**Evaluation:** Measure unsupported-answer delivery, false positives, verified-content retention, revision counts, and validator failures using paired drafts with and without validation. Milestone 5's live fixture and adversarial probe results demonstrate related behavior, but are not a direct replay of H05.

---

## Failure 3 — Multi-agent pattern: B04, run 1

### Original request

> For a quiet study session, suggest five tracks using preferences I expressed in previous conversations; distinguish known facts from guesses.

**Expected behavior:** Recall stored preferences and distinguish actual evidence of instrumental status from guesses based on recording titles.

### Observed result

| Metric | Baseline result |
|---|---:|
| Request ID | `B04` |
| Run | 1 |
| Category | Boundary |
| Final status | `budget_exceeded` |
| Correctness label | Incorrect (0) |
| Tool calls (CSV) | 4 |
| LLM calls | 15 |
| Memory reads | 4 |
| Latency | 91.553 s |

The agent successfully accessed episodic memory but failed to complete a grounded recommendation. The recorded final response reported that verification had been claimed without a successful verification call.

### Trace evidence

**File:** `evals/outputs/refactor-final/traces/b08830f0be7744930120124c/session-ffbe7d35-50ea-4e4c-ad64-45a279f838d3.jsonl`

| Line(s) | Event | Observation |
|---|---|---|
| 21 | `tool_call` | `search_past_sessions` succeeded at step 4. |
| 23 | `tool_call` | Unsuccessful `none` action. |
| 26, 28, 30, 32, 34, 36, 38 | `tool_call` | Seven unsuccessful `final_answer` calls at steps 6–12. |
| 39 | `final` | `budget_exceeded`. |

### Diagnostic question

Can separating preference retrieval from catalog research improve evidence provenance, preserve the distinction between facts and guesses, and produce more reliable personalized recommendations?

### Proposed pattern: Supervisor with specialized research workers

A supervisor coordinates a preference-retrieval worker and a catalog-research worker. The preference worker retrieves and attributes relevant prior preferences; the catalog worker verifies recording identity and reports the limits of available metadata. The supervisor combines their outputs, with final-answer validation remaining a shared safeguard.

**Why prompting or a simpler solution may be insufficient:** Combining memory retrieval, catalog research, and answer synthesis in one model context can make evidence attribution and task completion difficult. Separate worker responsibilities may make these dependencies explicit. However, a single-agent composite workflow or structured evidence pipeline could also solve the problem with less overhead. The baseline trace motivates a multi-agent experiment; it does not establish that multi-agent execution is necessary or superior.

**Evaluation:** Compare the supervisor-based architecture against the strongest available single-agent baseline using equivalent evidence, permissions, and task constraints. Measure recommendation correctness, preference grounding, unsupported metadata claims, completion, latency, and total model/tool calls. Do not count an MBID match as proof that a recording is instrumental.

---

## Summary of selected patterns

| Request | Observed failure | Pattern | Diagnostic focus |
|---|---|---|---|
| H08, run 1 | Budget exhausted after repeated failed finalization | Plan-and-Execute | Progress tracking and bounded completion |
| H05, run 1 | Incorrect answer accepted as `answered` | Validator-as-Wrapper | Evidence-grounded final answers |
| B04, run 1 | Memory retrieved, but verification and synthesis failed | Supervisor with specialized workers (proposed) | Preference/catalog evidence separation |

## Evaluation notes

- These are historical failures from the archived midterm benchmark, not induced examples.
- CSV tool-call counts are the archived benchmark metrics; they need not equal the number of `tool_call` trace events, which include control and unsuccessful actions.
- Preserve the original request IDs, evaluation labels, and trace files for reproducibility. Review archived traces for private information before redistributing them.
- Pattern selection represents an engineering hypothesis. Before–after evaluation is required to establish whether each pattern improves the selected failure, and comparisons should account for differing model configurations, provider data, and execution budgets.
- No claim is made here that the current rewrite has already passed these three original requests.
