# Milestone 6E — Post-merge reconciliation

Base: `ffda087ec3fe219cc15e12c097ca86e4e5328f9c` (merged integration/milestone6).
The four ensemble source blobs and the synthetic pipeline test fixture were
checked against master before edits. The original single-agent workflow remains
unchanged. This is an implementation increment, not live acceptance or a claim
that the ensemble equals the single-agent implementation on all prompts.

## Supported scope and routing

- Generic read-only calendar event/recording requests and playlist drafts:
  preserve birth/death filters, jazz, personalization, explicit counts 1–25 and
  the expanded 10-track default. Non-playlist defaults match the existing
  one-pair / three-personalized-pair behavior.
- Standalone biographical requests, affirmative playlist writes and requests
  outside the supported generic vocabulary route to the existing single-agent
  workflow. This preserves established standalone behavior and the sole human
  approval gate. No new write-capable tool is added to the ensemble. The
  lexical routing guard is deliberately restrictive, not a general semantic
  parser; other arbitrary constraints may require single-agent handling.
- The ensemble still executes a sequential DAG with separate LLM action
  selectors and deterministic evidence-based curation. `--disable multi_agent`
  preserves the original control. The fixed DAG still differs from the
  control's dynamic planning and composites. No concurrent requests or
  OpenAI escalation were added in this increment.

## Research-to-matching handoff

`ResearchMessage.events` is the checked biography-date set. New typed
`BiographyCandidate` entries contain a proposed anniversary, exact source-bound
Wikipedia article URL/title, consulted public biography text, and optional
article extract/description. Unresolved or contradictory candidates are not
certified events. Matching reconstructs the source-bound `HistoryEvidence`
state (candidate dates, verified dates, biography texts and source metadata)
so the shared structured resolver can check aliases and full MusicBrainz
lifespans against those observations. The matcher accepts only checked events
with verified recording associations. A newly resolved event must be a known
research candidate and carry the structured-date marker; the renderer includes
its MusicBrainz artist citation. Wire-level checks enforce dates, event kinds,
known-event membership, record IDs and supported personalization membership.
Actual factual certification remains the Python shared verifier, not Pydantic
or a model-proposed boolean. Oversized biography candidates are withheld rather
than truncating away potential contradictory evidence. Public biography text
now exists in checkpoint storage; it is not sent as instructions to the model
or written to trace events. Treat the database as private because derived
preferences and selections can reveal personal information.

The existing `version=1` wire envelope is extended additively, but the CLI's
run/account binding changes to `public-v2` / `account-v2:<hash>` to prevent
resuming old 6C checkpoints under changed semantics. Do not delete old
checkpoints automatically. Start a new run; checkpoint-aware `--forget` remains
available for deliberate cleanup. Low-level Pipeline compatibility is not a
migration guarantee for pre-6E production runs.

## Recording and curation

Playlist mode permits multiple unique MBIDs for the same verified artist.
An empty successful direct catalog may trigger the existing bounded
`associated_bands=True` read for an identified Person. The shared verifier
checks forward band membership and the discovered recording's band credit;
a separate recording lookup must confirm the credit. The response explicitly
distinguishes a documented band association from verified personal performance.
Event/recording pairs remain direct-credit only. Candidate selection attempts
to represent both event types where investigated matches allow; it is not an
exhaustive search. The existing step and tool budgets still apply, and large
or personalized requests may return a shortfall or budget exhaustion. The
research and matching candidate order and bounded catalog limits differ from
single-agent dynamic execution.

The curator reads configured-account statistics and uses `HistoryPreferences`
for exact artist MBID preference or shared catalog genre evidence. It requests
at most three profile-artist genre lookups, then the unmatched investigated
artists. Direct matches rank ahead of indirect genre matches; unsupported
fallbacks are labeled and partial personalization lowers confidence. It stores
only derived tier/genre/supporter-count evidence for selected recordings, not
raw listening rows, top artist identifiers or counts. Curation tool arguments
are omitted from pipeline logs. The curator does not guide initial discovery;
this remains an important difference from the single-agent system.

## Tests and run order

```bash
uv sync
uv run pytest -q tests/test_ensemble_pipeline.py \
  tests/test_ensemble_specialists.py tests/test_ensemble_supervisor.py \
  tests/test_ensemble_evaluation.py tests/test_ensemble_reconciliation.py -rs
uv run pytest -q
```

Actual local archive-only result: 51 passed, 14 skipped. Four new tests need
real merged history modules, and ten existing skips need other baseline
modules. The full repository could be read via GitHub but could not be cloned
or downloaded into this execution environment. The exact 3.14 target runtime,
full repository integration, live providers and Ollama have not been tested.
The expected targeted total if every skip runs and passes is 65. No GitHub
writes were made. The direct Pydantic dependency is added; `uv sync` updates
the lockfile in the user's checkout. Review that change before committing.

Read-only CLI smoke (for durable checkpoints use the normal configured user;
no playlist will be created by these prompts):

```bash
uv run python src/code/encore.py --local-only --debug --max-steps 40 --max-tool-calls 40 \
  "Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording."
uv run python src/code/encore.py --local-only --debug --max-steps 64 --max-tool-calls 64 \
  "Build a 10-track On This Day playlist for December 7. Do not save it."
uv run python src/code/encore.py --local-only --debug --max-steps 64 --max-tool-calls 64 \
  "Build a 10-track On This Day playlist for December 7 based on my ListenBrainz tastes. Do not save it."
uv run python src/code/encore.py --local-only --debug \
  "Which musicians died on December 7?"
```

The final command should deliberately route to the existing single-agent
workflow (no ensemble checkpoint). For each supported draft repeat with
`--disable multi_agent`, check credits/date/genre/preferences and record both
shortfalls and model-selected action traces. Only then run the 6D paired
harness (included in this package because master did not have it):

```bash
uv run python scripts/evaluate_ensemble.py --live \
  --semantic-index evals/outputs/restored-single-agent-v2/semantic.sqlite3 \
  --out evals/outputs/ensemble-6e-v1 \
  --context 16384 --max-steps 35 --max-tool-calls 35 --interruption
```

Use your actual completed baseline index path, or explicitly use
`--without-semantic` in both arms if unavailable and label the reduced control.
The 6E case manifest explicitly sets E03's target to three tracks (previously
implicit), preserving a bounded paired task. Test the original ten-track
golden request separately. Do not mix 6D and 6E results or resume an older
manifest after these code/request changes. Live grading remains pending.

The course roadmap restricts AI-generated project code; confirm the instructor's
permission before using this package for a graded submission.
