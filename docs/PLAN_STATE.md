# Phase 4.1 — Plan state prototype

This is a standalone development prototype, not a complete planning pattern. Before using AI-generated implementation code in a graded submission, confirm that your instructor permits it.

## Files

- `src/code/plan_state.py`: strict Markdown parser and state machine.
- `tests/test_plan_state.py`: offline tests with synthetic observations.

Run from the project root after copying these new files:

```bash
uv run pytest -v tests/test_plan_state.py
```

## Markdown contract

Each nonblank line has six pipe-delimited fields. IDs and tool names are lowercase identifiers. The initial plan contains only `[ ]` markers. Dependencies refer to earlier steps; `-` denotes no dependencies. Tools must belong to the allowlist supplied by trusted runtime code.

```markdown
1. [ ] discover | Discover historical candidates | tools=wikipedia_music_on_this_day | input=January 23 | done=At least one candidate | requires=-
2. [ ] dates | Verify historical dates | tools=wikipedia_summary | input=Candidate article titles | done=At least one verified date | requires=discover
```

The parser does not execute or evaluate any text. In phase 4.2, the planner must generate this format, and validation must also check that objectives and completion criteria match the actual request. A syntactically valid plan is not necessarily a good plan.

## State transitions

`PlanState.ready()` returns pending steps whose prerequisites completed. `blocked()` reports pending steps transitively blocked by failures. `observe()` records a trusted Python executor observation and refuses transitions for blocked or terminal steps.

- Three consecutive attempts without validated progress mark a step `[!]`.
- Validated progress resets the consecutive-stall counter, not the lifetime attempt counter.
- Permanent failures can mark `[!]` immediately, with an explicit reason.
- Verified completion marks `[x]`.
- A failed step cannot be retried without a future explicit revision mechanism.

`render()` returns Markdown with authoritative statuses. Raw provider observations are not inserted into the rendered plan. The observation API expects sanitized summaries, not credentials or full provider payloads.

## Boundaries and integration work remaining

The executor must independently compute `progress` and `complete` from validated evidence; passing model-provided booleans directly would undermine this design. The parser validates grammar, dependency ordering and allowed tool names, not semantic correctness of free-text criteria. The three-attempt policy bounds consecutive no-progress attempts; absolute per-step and global resource caps belong to the executor integration. No planner model calls, plan revisions, trace events, CLI flags or changes to existing execution behavior are implemented yet. The prototype was tested with Python 3.13.5 and pytest 9.0.2; the target repository uses Python 3.14+, so rerun locally.
