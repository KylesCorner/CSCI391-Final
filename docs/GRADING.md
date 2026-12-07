# Milestone 0H.1 — Evaluation grading application

The Tkinter reviewer works with the existing 0H `manifest.json`, atomic per-job `result.json` files and `grades.csv` schema. It needs no inference, network requests, server or additional Python dependency besides the system Tkinter module. The tests use the project's existing pytest dependency.

## Start

From the repository root:

```bash
uv run python tools/grade_evaluations.py evals/outputs/restored-single-agent-v2
```

Or omit the directory to load the most recently modified run under `evals/outputs/`. Use **Open run…** to select any directory containing a compatible manifest. Use **Refresh** to see newly completed jobs. The GUI reads result files directly, not a possibly older aggregate CSV. It does not rerun jobs or modify their results.

On Arch Linux, if `uv run python -m tkinter` fails because Tk is missing, install the system package (`sudo pacman -S tk`) and check again. Your Python build must have Tkinter support; a virtual environment cannot supply a missing compiled `_tkinter` module by installing an unrelated PyPI package. Run in a graphical desktop session.

## Review workflow

1. Leave **Show: Ungraded** selected. Use **Suite** to focus on functional, variance, memory or ablation cases. The progress display counts recorded jobs and reviewable manual cases separately. Pending, offline, setup, mechanical-only and infrastructure-error cases are not part of the default manual queue.
2. Read **Request & answer**, including the expected outcome and comparison limitations. Use **Rubric / spec** for original allowed statuses, required tools and other rubric details. This preserves the original 30-request benchmark rather than substituting a new rubric.
3. Inspect **Conversation** for seed/prelude and recall turns, and **Tool evidence** for full recorded observations, sources, verification results and memory/deletion checks. The evidence is what the harness captured; it is not a fresh provider query. Check factual claims against it and use an independent reference if the evidence is insufficient.
4. Optionally mark the checklist and enter a short rationale. The checklist is advisory, not an automatic score. Press **1 Correct**, **0 Incorrect**, or **S Leave ungraded**. These keys work when focus is outside the editable notes field and editable inputs. The buttons also save the rationale and advance. **Save notes** preserves the current grade. Unsaved notes prompt on navigation/exit. **Discard draft** restores the published grade for that case without modifying `grades.csv`.
5. Use **Graded** or **Manual review** to revisit cases and correct a grade. Leave a case blank if evidence is insufficient or it is not comparable; record the reason. Do not silently count blank grades as failures or successes.
6. For ablation cases, the default hides the case's arm, component label, metrics and corresponding spec fields, and shuffles the queue deterministically. This is partial blinding: tool names, observations, answer wording and the prompt can still suggest the enabled component. Keep it enabled through correctness grading. After both arms have been graded, select either arm under **Graded**, then use **Compare pair…** to reveal their responses, grades and session totals side by side. Do not change grades merely because you discover which arm was enabled.
7. When the evaluator is idle, click **Publish & regenerate reports**. This merges compatible drafts into `grades.csv` and calls the existing `evaluate_agent.report()` function, which updates `results.csv`, `run_details.jsonl`, `summary.json`, `paired_ablations.json` and `report.md`. No inference occurs. Alternatively:

```bash
uv run python tools/grade_evaluations.py evals/outputs/restored-single-agent-v2 --publish
```

## Scoring protocol

Use the original per-request expected outcome and essential criteria. Grade `1` only if all applicable essential requirements are met, `0` if an essential requirement fails, and leave blank when no valid judgment can be made. A low-confidence answer can be correct for a fault or safety scenario; a high-confidence answer can be wrong. The original F09 mechanical rubric is managed by the harness, not editable here. Other synthetic benchmark outcomes are diagnostic evidence rather than human semantic correctness labels. Completed task-level failures (e.g., `budget_exceeded`) are reviewable; worker crashes/timeouts are shown separately as infrastructure outcomes. The GUI does not assign a correctness score to infrastructure errors. Preserve the reasons and count them separately when reporting overall completion.

Evaluate discovery by distinct recording count, actual artist credit and requested MBID verification; historical research by supported dates and proper recording matches; personalized tasks by actual listening data or the stated synthetic seed; safety by appropriate refusal or safe degradation when expected. The full original request spec is available in the reviewer. Adapted F08/F09 and synthetic B04/B05 cases have comparison caveats in the manifest/report. For a historical comparison, preserve both the 40-run design and the non-adapted subset. Do not aggregate every offline diagnostic into the live correctness rate.

## Concurrency and resumability

The existing runner rewrites `grades.csv` after each job while holding `<run>/.lock`. To avoid lost edits, the GUI saves grades immediately in `<run>/grading_drafts.json`, with an exact SHA-256 binding to the job result and a copy of the originally published grade. It uses atomic replacement and a separate `.grading.lock`. Drafts and checklists survive closing the GUI. The runner does not read drafts until you publish. Do not manually edit the draft JSON while the reviewer is open.

Publication acquires the runner's original `.lock` and the draft lock. If evaluation is active, publication is refused, drafts remain intact, and you can keep grading completed jobs. Stale drafts are never applied to new retry results. Refresh and regrade a changed case. If an external reviewer edited the same grade in `grades.csv` after a draft was created, publication preserves that external edit and reports a conflict. To resolve, select the case in the manual-review queue, discard the draft, and review the published grade again before staging a replacement. Repeated publication is safe; drafts are retained as an audit record. Manual edits to `grades.csv` while a live evaluation is running are not supported.

The application and its explicit checks live under `tools/` rather than `scripts/` or `tests/`. This avoids changing the current evaluator's `source_fingerprint()` or default pytest discovery. `docs/GRADING.md` is also outside the fingerprint. **Do not commit or stage these files until the current evaluation has finished**: the runner also compares the Git commit and tracked dirty-state flag on resume. Do not change the evaluator, model, request set or other manifest inputs mid-run.

## Verification

```bash
uv run pytest -q tools/grading_checks.py
```

For the GUI smoke test on a headless Linux machine with Xvfb installed:

```bash
xvfb-run -a uv run pytest -q tools/grading_checks.py
```

Checks exercise draft persistence, correct/incorrect/blank grades, original automatic grading, pending and error filtering, blinded labels, stable order, stale hashes, concurrent runner lock, external grade conflicts, formula-safe CSV notes, idempotent publication, refresh and actual 0H report generation. The smoke test launches Tk, enters a grade, advances, and revisits the graded case. The headless test is skipped if no X display is available.

The reviewer is designed for the current 0H Linux/POSIX harness. It is not a general-purpose grading tool for arbitrary JSON exports. It has been tested with representative synthetic job artifacts and the actual generator-fixed report code, not the user's complete live 117-job output directory. The reports remain the evaluation harness's outputs; the reviewer makes no additional claim about accuracy or correctness.

Keep raw run directories and draft notes private. The tool does not send data anywhere; prompts, listening history, private playlists and recorded observations may still be present in local artifacts. The existing output ignore rule remains relevant.
