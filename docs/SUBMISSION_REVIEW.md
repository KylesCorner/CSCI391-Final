# Milestone 9 — submission review and cleanup

This is a review checklist for the frozen release, not a completed graded workbook or instructor sign-off. The course roadmap restricts public AI-generated project code, workbook answers and slides; confirm permitted assistance, model configuration and required sign-offs with the instructor. Review and author-verify the documentation before submitting it.

## A. Documentation-only change

The replacement root README and documentation index centralize the final launcher, topology, pattern tradeoffs, pinned MCP policy, recovery and measured limitations. New documents are under `docs/`. No source, tests, scripts, knowledge, prompt files, dependency files, benchmark definitions or prior milestone reports are modified. The prompt provenance supplement intentionally lives under `docs/` to avoid changing the fingerprinted `prompts/` tree. The original milestone checklist is not overwritten with unverified marks.

From your repository root, after applying the documentation package:

```sh
FROZEN=f633c35ef7b423bbc6ba26556771bc723a1f964a
git status --short
git diff --check
git diff --stat
git diff --exit-code "$FROZEN" -- src/code prompts knowledge scripts tests pyproject.toml uv.lock evals/agent_requests.json evals/ensemble_requests.json evals/faults evals/semantic_questions.json
```

The last command should return no differences. Inspect untracked files too; Git diff does not show them. Review the documentation changes and explicitly stage only intended files. Leave the freeze tag unchanged. A documentation commit has a different Git revision even when the runtime fingerprint remains unchanged; use the frozen revision for exact experiment reproduction.

## B. Evidence candidates

`evals/outputs/submission-review/` contains nine candidate session trace projections with one output record per original source line. The `source_index.csv` records original paths, line counts, source bytes SHA-256 (projection bytes for MCP fault uploads), key line references and scope. These projections deliberately omit payloads, arguments, prompts, answer text, account data and arbitrary free-text fields. They are not unmodified original traces. Inspect the original traces locally and prepare the format required by the course; do not assume projections alone satisfy a requirement for complete sanitized session traces. Copy only reviewed evidence to the actual submission bundle. Retain original files privately. Some provider-level events use session scope even during ensemble execution; use pipeline events and the separate acceptance report for stage/run correlation.

| Evidence category | Candidate | Original one-based lines |
|---|---|---|
| MCP discovery + successful read | `01-plan-revision.jsonl` | discovery line 6; see source index for successful call |
| Dynamic plan revision | `01-plan-revision.jsonl` | 87, 245 |
| Validator revision/exhaustion | `02-validator-revision.jsonl` | 26, 28, 30 |
| Denied approval | `03-denied-approval.jsonl` | 10; export_playlist approval false (not evidence of a successful approved write) |
| Typed handoff and successful ensemble | `04-ensemble-success.jsonl` | 7, 87–89, 165, 170, 172 |
| Process interruption | `05-interrupted.jsonl` | 218, 220; confirm actual kill in acceptance JSON |
| Checkpoint resume | `06-resumed.jsonl` | 5, 7, 37, 42, 44, 49 |
| MCP unavailable | `07-mcp-down.jsonl` | 26, 30, 31, 363 |
| MCP crash after a read | `08-mcp-crash.jsonl` | 24, 36, 40, 41, 379 |
| Hostile summary | `09-mcp-injection.jsonl` | 27, 352, 356 |

Negative outcomes are useful evidence. The fault cases establish bounded degradation and no observed prohibited mutation for these trials, not universal safety. The plan revision trace is evidence that the planner revises after a no-progress limit, not that the revised request necessarily succeeded. The validator trace demonstrates a bounded failure, not a successful correction. Use separate tests/trace evidence for malformed-message rejection, approval-before-successful-write and forget if required; those are not established by these nine candidates. Do not perform a destructive real-account operation to manufacture evidence.

## C. Workbook preparation (author-completed)

Use the actual assignment workbook and the instructor's rubric. The following is an evidence-location checklist only, not drafted workbook answers.

| Section / topic | Where to inspect | Author action |
|---|---|---|
| A: failure-driven pattern choices | `docs/BASELINE_FAILURES.md`, original midterm archive, baseline comparison | Explain diagnostic questions and alternatives in your own words; confirm professor sign-off |
| B: trace evidence | Candidate index, original trace files, milestone 7 fixture/test evidence, checkpoint acceptance | Verify exact line references; find malformed-message rejection and other required missing events |
| Evaluation | Milestone 8 `results.csv`, `ablation_table.csv`, `baseline_comparison.csv`, fault review | Review grading, explain observed regression and negative results, distinguish strict completion from literal rubric |
| D: written questions | Actual workbook Section D | Answer the instructor's questions yourself under course policy |

## D. Repository hygiene — non-destructive checks

The frozen repository already has ignore rules for `.env`, traces, memory, checkpoints, virtual environments and caches. `evals/outputs/.gitignore` excludes generated output while preserving its own ignore file. Do not remove that nested ignore file. Ignore rules do not remove tracked files.

```sh
git check-ignore -v .env traces/example.jsonl memory/example.sqlite3 checkpoints/example.sqlite3 evals/outputs/example/results.csv
git ls-files -ci --exclude-standard
git ls-files -- '*.sqlite' '*.sqlite3' '*.db' '*.jsonl' '*.log' '*.zip' '.env' '.env.*'
git ls-files -- 'evals/milestone4/**' 'writeup/**' 'request_*.json' 'offline_results.json' 'evals/phase44-fixtures/**' 'docs/docs/**'
```

Inspect the paths locally: historical milestone 4 traces, writeup JSONL files, scratch request/result artifacts, the nested duplicate documentation path and the oddly named phase44 fixture are tracked in the frozen tree. These are review candidates, not proven junk or proven leaks. Preserve original evidence, compare duplicates, and check code/test references before removal. Do not delete fixtures, raw traces, logs, memory, checkpoints or Git history automatically. If a credential is exposed, rotate it and resolve repository/history disclosure deliberately; a new ignore rule or ordinary deletion is not sufficient.

Optional first-pass filename-only scan of tracked text (false positives and false negatives are expected; placeholders and variable names can be legitimate):

```sh
git grep -Il -E '(OPENAI_API_KEY|LISTENBRAINZ_TOKEN|Authorization:|Bearer [A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{20,})' -- . || true
```

Inspect matches privately, including earlier commits if necessary. Do not paste secrets into ChatGPT or the submission. Check raw payloads, usernames, listening history, account-specific rankings, local endpoint addresses, credentials, stderr and DB contents. The scan does not establish that a repository is secret-free. If available locally, use a dedicated secret scanner as an additional check. Review the candidate projections and final CSV/report for residual private data, including derived preference information. Keep `evals/outputs/` private; explicitly copy only sanitized final materials to the submission destination rather than force-adding private run directories.

## E. Submission checklist

- [ ] Verify documentation against the frozen source and local launch commands.
- [ ] Inspect the Git diff and preserve the freeze tag; do not update evaluated prompts/dependencies.
- [ ] Review and accept proposed Milestone 8 grades and consolidated metrics.
- [ ] Select at least six representative sanitized original session traces in required format; verify all line references.
- [ ] Locate malformed-message rejection and any missing write/forget fixture evidence; record absence if unavailable.
- [ ] Complete actual workbook sections, including A, B and D, using permitted tools and obtain required sign-off.
- [ ] Complete repository, current tree/history and submission-file secret/privacy review.
- [ ] Package code, prompts/changelog, unit fixtures, evaluation CSV, ablation table, documentation, trace evidence, completed workbook, slides PDF and recording according to rubric.
- [ ] Confirm approved model/tool usage with instructor.
- [ ] Prepare and record Milestone 10 demonstration.

The final evaluation is complete for the development roadmap; formal graded acceptance remains subject to the assignment and author review. No runtime changes, new inference runs, workbook answers, destructive cleanup or remote Git writes were made by this package.
