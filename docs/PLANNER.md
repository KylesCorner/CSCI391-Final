# Milestone 4.2 — Initial plan generation

This module is additive and requires phase 4.1 (`src/code/plan_state.py`). It uses the existing `LLM.generate(prompt, *, system=None)` interface. It does not execute tools or alter the existing agent, history controller, or ReAct loop.

## Install and test

Extract the phase 4.2 archive into the repository root, after installing phase 4.1.

```bash
uv run pytest -q tests/test_plan_state.py tests/test_planner.py
uv run pytest -q
```

## Interface

```python
from planner import Planner, PlannerError

planner = Planner(local, trace=trace, max_attempts=2, max_steps=12)
state = planner.create(request, authorized_tool_definitions)
print(state.render())
```

Use the routed, authorized tool definitions from the real registry when integrating. Both Encore's flat schema and Ollama-style nested function schema are accepted. The caller must include `final_answer` if it wants the dedicated finalization step constraint. If included, `final_answer` must be the sole tool of the final step and depend transitively or directly on every earlier step.

The planner uses the existing local text-generation interface, supplies the request and authorized schemas as JSON data, and validates the returned Markdown through `PlanState`. It retries malformed output once by default (configurable from one to three total generation attempts). An inference exception is not retried. Invalid output or failed inference raises `PlannerError`; there is no silent fallback or fabricated successful plan. The caller must account for planning inference in the run-level budgets and decide how to report or recover from failure.

The default plan limit is 12 steps (configurable up to 24); each line is limited to 900 characters. A valid plan has initially pending steps, unique identifiers, known tool names, and only backward dependencies. This is structural validation: it does not prove that the chosen tools are sufficient or the completion criteria are true. Runtime evidence checks, active-step enforcement, absolute per-step budgets, revision, and `--disable planning` are later phases.

## Standalone live model smoke check

This example exercises the real local LLM interface with a small synthetic schema list. It is deliberately not an MCP discovery or live agent execution test. Run from the repository root with your normal Ollama environment configured:

```bash
uv run python - <<'PY'
import sys
sys.path.insert(0, 'src/code')
from llm import LLM
from planner import Planner
from tracing import Trace

trace = Trace()
schemas = [
    {'name': 'wikipedia_music_on_this_day', 'description': 'Discover candidate events',
     'parameters': {'type': 'object', 'properties': {
         'month': {'type': 'integer'}, 'day': {'type': 'integer'}}}},
    {'name': 'wikipedia_summary', 'description': 'Retrieve biography evidence',
     'parameters': {'type': 'object', 'properties': {'title': {'type': 'string'}}}},
    {'name': 'final_answer', 'description': 'Return the sourced result'},
]
state = Planner(LLM('ollama'), trace=trace).create(
    'Find one sourced musician birth or death on January 23.', schemas)
print(state.render())
print('Trace:', trace.path)
PY
```

The actual integration must use runtime-discovered and authorized schemas, not the synthetic list above. No provider tool is executed by this smoke check.

## Trace contract

`plan_attempt`: revision 0, attempt number, started/ok/rejected/error status; failure reason is a fixed category. `plan_error`: malformed-plan retry exhaustion. `plan`: accepted revision 0, pending status, generation attempts, step count, and `markdown_lines` (array of numbered Markdown strings). The array format avoids the existing `Trace.scrub` 1000-character per-string truncation for normal generated lines.

Inspect the accepted plan with:

```bash
jq -r 'select(.event == "plan") | .markdown_lines[]' traces/YOUR_RUN_ID.jsonl
```

Raw invalid model responses, raw request text, exception details and schema payloads are not logged by this module. The accepted model-generated plan is logged; the prompt requests symbolic inputs and the configured ListenBrainz username is redacted in traced lines. The existing trace logger additionally scrubs configured secrets. This is not a guarantee of PII removal: inspect traces before submission and do not include private data in test requests.

## Scope and next phase

Phase 4.2 is a standalone prototype: no agent integration, no plan revision, no live model behavior verified, and no claims of full rubric completion. Phase 4.3 should pass the authorized tool set after routing and discovery, preserve the existing evidence and authorization safeguards, inject the current plan into each model iteration, and update plan state using trusted executor observations rather than model assertions. Planner inference must be budgeted and traceable. Preserve a baseline with planning disabled for the later ablation.

## Phase 4.2 follow-up — live planner quality regression

The December 4 live smoke test (run `24afe845c342475f818396e645ec0118`)
accepted a seven-step plan with five repeated `wikipedia_summary` steps using
`title=january_23`. Preserve that original trace as evidence of a structural
validator accepting a semantically defective plan.

The updated planner prompt shows a compact three-step example and instructs the
model to bind symbolic inputs to discovered candidate article titles. Two
narrow checks reject literal calendar-day inputs to standalone biography steps
after discovery, and duplicate standalone biography steps with identical
normalized inputs. Rejections use fixed trace reason codes
`calendar_title_for_biography` and `duplicate_biography_read` and targeted retry
feedback. The generation-attempt limit is unchanged. No raw rejected text is
logged. Distinct candidate titles remain allowed. These checks do not validate
arbitrary natural-language inputs, completion criteria, or every possible
redundancy; executor-side evidence validation is still required.

The exact seven-step output is an offline regression fixture. Its corrected
three-step response is scripted, not evidence of successful live regeneration.
Rerun the standalone live smoke check to test actual Ollama behavior.
