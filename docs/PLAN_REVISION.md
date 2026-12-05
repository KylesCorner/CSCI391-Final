# Milestone 4.4 — Bounded plan revision

Requires the installed Phase 4.3 implementation (including its planner.py and
existing tests). Extract these full replacement/new files at the repository root.
No installer, Git patch, or additional dependency is required.

## Policy

Initial plan generation still uses the local LLM and the existing stage contract.
The revision policy is deliberately deterministic. After three consecutive
non-progress observations in an investigation, the step is marked `[!]`. At the
next logical execution boundary, if eligible actions and budgets remain, a new
investigation step with a fresh ID replaces the failed one. Its strategy is
changed from broad choice among eligible actions to the first controller-prioritized
eligible action at each iteration. The failed plan remains in the trace; the
current plan retains all completed states and rewires pending dependents to the
replacement. Completion criteria, tool authority, and prerequisites are unchanged.
The HistoryWorkflow evidence, attempted-action ledger, and catalog are retained.
No provider reads or model calls are added by revision itself.

At most two revisions per request are allowed. The 30 investigation primitive-read
cap is shared across all revisions; discovery/preference caps and global ReAct and
composite caps remain unchanged. Revisions are not attempted inside a composite
or when only finalization capacity remains. Empty discovery, unavailable
providers with no remaining alternatives, and exhausted budgets are not repaired
by broadening authority or resetting counters. If no revision is possible, return
verified partial results or an explicit limitation. The failed step stays failed.

This is constrained plan revision, not unconstrained LLM replanning. It does not
establish that the planning-enabled agent outperforms the pre-planning controller.
The pre-planning controller already advances through unattempted candidates.

## Tests

```bash
uv run pytest -q tests/test_plan_state.py tests/test_planner.py tests/test_plan_executor.py tests/test_plan_revision.py
uv run pytest -v tests/test_planning_integration.py tests/test_plan_revision_integration.py
uv run pytest -q
```

The new full-agent fixture intentionally prepends three jazz-musician candidate
biographies whose date is January 24 instead of January 23. Both planning ON and
OFF should produce the valid Hugh Masekela fixture. Only planning ON should emit
one plan_revision event. This tests recovery relative to the Phase 4.3 stalled plan,
not an improvement over the original controller. Fixtures are synthetic and do
not represent live provider failures. Do not alter the production evidence rules.

For persistent test traces, set a pytest base temp directory explicitly:

```bash
uv run pytest -v tests/test_plan_revision_integration.py --basetemp=evals/phase44-fixtures
find evals/phase44-fixtures -name '*.jsonl' -print
```

Pytest clears the named base temp directory on the next run. Copy retained traces
elsewhere first, and review for private data before sharing.

## Trace inspection

```bash
jq -c 'select(.event=="plan_revision" or .event=="plan_revision_skipped" or .event=="plan_complete")' TRACE.jsonl
jq -r 'select(.event=="plan_revision") | "BEFORE", .previous_markdown_lines[], "AFTER", .markdown_lines[]' TRACE.jsonl
```

`plan_revision` records the failed ID, unsuccessful count, old/new numbered plans,
preserved IDs, next tool, cumulative stage reads and remaining global capacity.
`plan_revision_skipped` explains why revision was not possible; `plan_complete`
records revision count, archived failed IDs and cumulative stage reads. Revision
numbers in later plan events reflect the active revision. The final current plan
can be complete even when the historical plan contained a failed objective; the
failed objective remains visible in the recorded previous plan.

## Verification in packaging environment

88 standalone planning tests passed under Python 3.13.5, including nine new
revision tests. All replacement Python modules compile. The full repository
integration tests and live Ollama tests must be run in the target environment.
