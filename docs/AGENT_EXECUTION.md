# Agent foundations and replaceable execution

## Four-question rule

Encore meets the agent design questions through these concrete responsibilities:

1. **Open-ended trajectory:** the model chooses whether to search, refine a query,
   inspect a recording, obtain history, or finish based on observations. The loop
   does not prescribe a request-specific sequence.
2. **Variable inputs:** free-text requests and follow-up messages can contain
   different artists, dates, constraints and listening preferences.
3. **Open output space:** the result may be an explanation, sourced catalog
   research, a limitation, or a failure outcome rather than one fixed response.
4. **Genuine external action:** registered handlers make real catalog/history API
   reads and approval-gated playlist writes. Unit tests substitute explicit
   fixture handlers; live writes have not been exercised by those tests.

## Five agent parts

| Part | Implementation |
| --- | --- |
| Model | Local Ollama and selective OpenAI clients in [llm.py](../src/code/llm.py) |
| Tools | [ToolRegistry](../src/code/tool_registry.py), Brainz and Wikipedia adapters |
| Memory | Session messages in [EncoreAgent](../src/code/agent.py); tool observations/cache in the execution context |
| Loop | [ReActLoop](../src/code/react_loop.py), independent of provider/client construction |
| Termination | Loop-owned RunStatus and structured AgentResult in [execution.py](../src/code/execution.py) |

Conversation memory remains **in-process only**. The additional
[music tools](MUSIC_TOOLS.md) provide a minimal local preference/index store,
not the later automatic memory, compression, retention or deletion pipeline.

## Strategy boundary

EncoreAgent owns clients, runtime discovery, domain routing, conversation state
and selective cloud consultation. It supplies an execution strategy with a
LoopContext containing messages, provider-neutral schemas, chat and dispatch
callbacks, budgets and a trace sink.

ReActLoop.run(context) chooses actions, executes through the supplied callback,
feeds delimited observations back to the model, and returns AgentResult. It
imports no Ollama, OpenAI, MusicBrainz or Wikipedia clients.

A future Plan-and-Act strategy implements the same ExecutionLoop.run(context)
contract and is injected with EncoreAgent(loop=...). It can use the existing
callbacks without taking ownership of clients or changing CLI flags. A test
demonstrates this substitution. Planning itself is not implemented yet.

## Budgets and termination

The default is **12 reasoning steps per user turn** and 16 requested tool calls.
One step is one execution chat call, including the response that finishes.
The separate domain-router call is not a ReAct step. Overrides must be positive
integers and are available in the constructor and CLI.

There is no extra model turn after budget exhaustion. Batched actions cannot
execute beyond the tool budget. Deep cloud synthesis is not performed after a
budget, stall or policy stop. Transient tool failures are not cached; only
registered read-only tools opt into the per-turn success cache.

### One-shot route recovery

An empty execution reply gets at most one recovery attempt in the same loop.
A request for a tool outside the active route can use that same single attempt.
EncoreAgent supplies a callback exposing all already-registered tools; it does
not rediscover MCP servers, rerun the router, execute the rejected call, or reset
conversation, approvals, cache, steps or tool-call counts. The model must choose
an action again after seeing the new schemas. Previously completed actions are
not automatically replayed. Cloud availability and write approval are unchanged.
Standalone loops without the callback can retry an empty reply with the same
schemas. Transport/malformed-response failures do not trigger this retry.

Recovery consumes the next ordinary reasoning step and never adds a call after
budget exhaustion. A second empty reply is stuck. Recovered answers conservatively
have low confidence because an execution failure was observed. A plausible but
wrong textual answer or selection of an irrelevant available tool is not detected
automatically; this is not a general semantic correctness check.

Traces include `route_recovery` with trigger, expansion, attempt and available
tool names. `llm_call` distinguishes empty replies from text and logs content
length, never raw model text. The original `route` remains visible for diagnosis.

| Status | Executor condition |
| --- | --- |
| answered | A valid final answer, or nonempty legacy text, with no observed tool errors and no low-confidence claim |
| answered_low_confidence | An answer after an observed tool failure, a low-confidence final, or a model claim of a non-answer status |
| stuck | Three consecutive identical actions, repeated empty replies, a malformed reply, or an execution-model failure |
| budget_exceeded | Step or tool-call budget is reached before finishing |
| policy_halt | The executor raises PolicyHalt; a model cannot issue this status |

The registry preserves PolicyHalt for the loop. The agent's executor now gates
writes explicitly; the music tools use PolicyHalt for forbidden playlist deletion.
Deterministic tests deliberately induce every status; they do not claim that a
live model is perfectly reliable.

## Structured final answer

The loop always exposes final_answer, independent of the selected domain.
The tool requires status, answer, confidence (high/medium/low), and a list of
sources. It must be called alone, after observing any earlier actions. Python
validates its inputs and overrides unsupported model status claims.

For compatibility, nonempty plain assistant text is also normalized into the
same AgentResult.final_answer structure. It has medium confidence by default,
low confidence after an observed error, and an empty sources list. This does not
pretend that plain text supplied explicit citations.

Source strings supplied by the model are not yet independently verified against
catalog evidence. Likewise, a prior tool error conservatively lowers confidence
even if a later call recovers. A future evidence validator can refine both rules.

## Usage and tests

    uv run python src/code/agent.py --local-only --interactive
    uv run python src/code/agent.py --local-only --json --max-steps 4 "Find Django Reinhardt's artist MBID"
    uv run pytest -q tests/unit tests/test_agent_smoke.py

Interactive mode retains messages until exit or /clear. The Python API supports
successive ask() calls on one instance and clear_conversation(). Each new turn
gets fresh tool/step budgets; source/error state is scoped to that turn.

Existing --local-only, --deep and --debug flags remain. --local-only still means
no commercial model, not no network. --json exposes the structured final answer.
The loop emits sanitized llm_call, tool_call and final events; the composition
layer emits turn_result after optional deep synthesis.

Offline tests cover observation-driven multi-step execution, all five statuses,
strict budgets including batched calls, invalid final arguments, model status
overrides, cache/retry behavior, follow-up context, clearing, and strategy
substitution. Trace assertions show action/observation turns and final status.
