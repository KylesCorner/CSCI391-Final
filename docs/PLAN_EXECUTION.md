# Phase 4.3 — Experimental Plan-and-Execute integration

Install phases 4.1 and 4.2 (including the phase 4.2 fix) first. Extract this
archive from the repository root, then run `uv run python install_phase3.py`.
The installer checks exact integration anchors and preserves an agent.py backup;
it does not run git commands. Review `git diff` before testing. Do not commit the
backup. The archive replaces planner.py with the phase 4.2 fixed version plus
optional execution-contract validation and guidance.

## Run

```bash
uv run pytest -q tests/test_plan_state.py tests/test_planner.py tests/test_plan_executor.py
uv run pytest -v tests/test_planning_integration.py
uv run pytest -q
uv run python src/code/agent.py --local-only --debug --history-composites --planning --max-steps 25 --max-tool-calls 35 "Find music-history events on January 23 involving jazz musicians and connect one to a MusicBrainz recording."
```

Planning is opt-in. Omit `--planning` or add `--disable planning` to retain the
original controller. Keep all other flags constant in comparisons. This phase
supports the On This Day **recording** workflow with composites only; other
routes retain existing execution. The standalone biography-only smoke test
continues to use Planner.create without the execution contract.

## Design

The planner proposes numbered Markdown under a strict, fixed execution-stage
contract: optional preferences, discovery, candidate investigation, answer.
The investigation groups biography, identity, catalog, recording verification
and optional artist genre reads because HistoryWorkflow finishes a candidate
before opening another. It is a constrained planner, not a generic autonomous
plan executor. The generated prose is advisory; Python checks tool groups and
dependencies, derives date/count/identity from the request and evidence, and
never treats the plan's input strings as executable arguments. Semantically
incorrect prose can still pass structural checks. This phase alone does not
establish that planning improves the existing workflow.

The PlanState gates HistoryWorkflow's eligible actions, including composite
children, and observes the authoritative evidence after each primitive. The
plan is reintroduced as data on each actual execution-model inference, not
controller-only operations. It is not inserted as a system instruction.
Successful new verified dates/identities/catalog candidates/recordings or
usable genre evidence count as investigation progress; three consecutive
non-progress observations mark the step failed. Statistics-range fallback is
bounded and counts as advancing the optional preference objective. Absolute
step read caps: preferences 4, discovery 1, investigation 30. The existing
shared composite read and ReAct action budgets still apply (including reserved
finalization). Initial planner generation has a separate maximum of two calls;
count plan_attempt started events in total inference costs. No extra provider
retry or hidden read is introduced. Finalization is counted only when the loop
returns an actual final_answer result; failed prerequisites remain visibly
failed/blocked even when the deterministic renderer returns a partial answer.

The existing workflow's original controller fallback remains active. On a
failed planning step, phase 4.3 stops further investigation and returns the
verified evidence/limitations. Phase 4.4 will implement explicit revisions and
preserve completed work. A run may stop earlier than the unplanned workflow
because of planning's stall limit. No plan_revision event is emitted yet.

## Trace inspection

```bash
jq -r 'select(.event=="plan" or .event=="plan_update" or .event=="plan_complete") | .event, (.markdown_lines[] // empty)' traces/RUN_ID.jsonl
jq -c 'select(.event=="plan_step_attempt" or .event=="plan_config")' traces/RUN_ID.jsonl
```

Trace lines redact the configured account and pass through the existing trace
scrubber. Review traces for private data before sharing. The new local tests
exercise state transitions, contracts and a fixture wrapper; the repository
integration tests must be run in the target uv environment. No live service
or full-repository test run was performed in the packaging environment.
