# Milestone 6B — Concrete specialists (experimental)

**Prerequisite:** apply 6A. Freeze and collect the 0H single-agent baseline before
running the experimental ensemble. This archive does not modify `agent.py`, its
CLI, planner, validator, memory, or evaluation harness. It is not a complete
Milestone 6 implementation.

## Design

The existing `Pipeline` drives a distinct choose–act–observe loop for each
specialist. `HistoryResearchAgent` and `RecordingMatcherAgent` each have separate
state, prompts, eligible tool schemas and Ollama decisions. They share one model
client (not a conversation) and the supervisor's persistent step budget. One
nonterminal `choose` invokes the local model at most once. Termination and
message production are deterministic. The model may choose any exact eligible
action; malformed or ineligible proposals trigger a traced deterministic fallback.
No arbitrary model-generated tool arguments reach the registry. Provider results
are not copied into the model conversation; only compact eligible-action lists
and derived date/genre/count constraints are included.

| Stage | Tools | Output |
|---|---|---|
| Research | `wikipedia_music_on_this_day`, `wikipedia_summary` | Date- and genre-verified historical events |
| Matching | `musicbrainz_search_artists`, `musicbrainz_get_artist_recordings`, `musicbrainz_lookup_recording` | Recording and artist MBIDs, title and credit linked to an input event |
| Curation | `listenbrainz_top_artists` | Ranked subset of verified recording IDs |

Research reuses the repository's `HistoryEvidence.observe` biography checks and
`genre_verified`. It only considers candidate titles obtained from the configured
day discovery, requires a corresponding article summary, and does not accept
provider output for a different title. At most ten candidate titles are examined;
for a normal request it seeks count+1 verified events, or count+2 for personalized
requests, capped at ten. This is a heuristic reserve, not a completeness guarantee.

Matching constructs a fresh `HistoryEvidence` state from typed, verified events,
uses the existing artist ambiguity and exact-name checks with limit 5, requests
at most three artist-credited catalog candidates per resolved artist, and checks
lookup MBID plus actual artist credit before passing observations to the existing
verifier. It deduplicates artists and recording MBIDs. It seeks the requested count
or count+1 for personalized requests (max ten). It does not use `verify_recordings`
batch calls yet. Names alone are not recording identity evidence. Exact artist-name
uniqueness is limited to the returned catalog search results, not globally proven.

Curation is intentionally deterministic: the first two specialist loops satisfy
the structural requirement; a third LLM call is unnecessary for numeric ranking.
It reuses `HistoryPreferences` to enforce the configured account and statistics
range, bounded range fallback, and exact artist MBID/listen-count evidence. Only
positively matched recordings are labeled personalized. If no positive matches
exist it returns generic verified recordings with `personalization=unavailable`.
If fewer than requested are supported it returns fewer, with low confidence.
Genre-profile personalization is deferred; this is a narrower strategy than the
single-agent history workflow. No listening rows or usernames cross agent messages
or enter the model. Checkpointed selections are still potentially private.

## Wiring preview (Python API, not a CLI command)

In the existing application environment, after Wikipedia discovery and registration
of the read tools in the existing registry, use the following API. Do not create
an additional registry or client that bypasses the existing retry or policy layer.
Use the existing local `LLM('ollama')` client and `Trace` instance, trusted user
scope and session authorization checks. For now use only explicitly approved
non-private read-only test requests and isolated test checkpoints. Do not pass
untrusted account names from user prompts or model output.

```python
from uuid import uuid4
from ensemble.checkpoints import Checkpoints
from ensemble.messages import Request
from ensemble.pipeline import Pipeline
from ensemble.specialists import build_specialists

# local, registry, trace and trusted_scope are existing supervisor objects.
# registry must already contain the runtime-discovered Wikipedia tools.
request = Request(run_id=uuid4().hex, month=1, day=23, count=1, genre='jazz')
pipeline = Pipeline(
    store=Checkpoints('checkpoints/ensemble/runs.sqlite3'),
    registry=registry,
    agents=build_specialists(model=local, registry=registry, trace=trace),
    trace=trace,
)
result = pipeline.start(trusted_scope, request, max_steps=40)
# Later, with the same authorized scope and configuration:
# result = pipeline.resume(trusted_scope, request.run_id)
```

`build_specialists` takes a snapshot of read-only registry tool schemas; call it
only after MCP discovery. Curation uses `LISTENBRAINZ_USER` unless the trusted
supervisor provides an explicit configured username. The curated message contains
IDs only; a future renderer must join these with matching messages and preserve
sources. All operations remain read-only; no playlist writes or episodic memory
writes are performed. 6C must enforce session policy (including private/no-save
requests, scope authorization and denial of preference reads) before wiring this
into the real CLI; a read-only registry alone is not complete session policy.

## Failure and budget policy

- A required discovery failure or total biography read failure raises a stage
  error; an unsuccessful but valid evidence search returns empty/partial evidence.
- If matching finds no verified matches and encounters failed provider reads, it
  raises a stage error. Partial verified matches survive when possible.
- Optional curation provider errors degrade personalization; unexpected optional
  stage exceptions use the existing supervisor fallback. No new IDs are introduced.
- Provider retry remains the responsibility of the existing registry/provider
  layer. The specialists do not retry the same logical action.
- A single shared persisted budget charges model decisions, tool actions (one per
  nonterminal decision) and terminal decisions, including deterministic curation.
  The default 6A budget of 25 can be tight for larger requests; 40 is suggested for
  the initial fixture/demo. Exhaustion returns `budget_exceeded`; it does not reset
  on resume. No within-stage partial checkpoint or budget allocation is added.
- Restarting a failed stage repeats its read-only work. Completed stages are not
  replayed. Model fallback does not itself invalidate independently verified data.

## Traces and prompts

In addition to 6A `agent_msg`, `agent_step`, `checkpoint`, `resume`, and outcome
traces, `agent_model_call` includes stage, run ID, accepted/fallback status and
elapsed milliseconds. No prompt, tool arguments, private username or raw data are
recorded by this event. It does not yet integrate all legacy inference/token/tool
trace metrics into the evaluation harness. Existing providers may emit their own
sanitized diagnostics; audit them before live use.

Prompt changelog: 6B/v1 adds `prompts/ensemble/research.md` and
`prompts/ensemble/matching.md`. Curation is a deterministic policy documented
above, not a model prompt. The local client uses Ollama function wrappers, as in
the existing single-agent `model_chat` adapter.

## Tests

```bash
uv run pytest -q tests/test_ensemble_pipeline.py tests/test_ensemble_specialists.py -rs
uv run pytest -q
```

The specialist test suite has isolated tests for model-controlled selection,
invalid/forbidden actions, schema availability, catalog credit, lookup identity,
and ranking; six tests exercise actual repository `HistoryEvidence` and
`HistoryPreferences` with synthetic provider responses. Those six explicitly
skip if the baseline modules are unavailable. In a complete checkout they must
run (inspect skip reasons); no network or Ollama is required for these tests.
All live and full repository integration results remain to be established.

## Remaining work (6C/6D)

- Route only supported On This Day requests to the ensemble, keep existing
  single-agent behavior for other requests and `--disable multi_agent`.
- CLI `--resume`, session/approval and deletion integration, final result
  rendering, planner/validator and sole memory-writer ownership, provider
  lifecycle/offline mode and shared tool-call/trace accounting.
- Live Ollama execution evidence, run interruption with real specialists,
  offline failure injection, controlled paired comparison with frozen 0H.
- Verify the course's restrictions on AI assistance before using this code for
  assessment.
