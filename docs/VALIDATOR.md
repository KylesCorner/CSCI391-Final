# Milestone 5 — Validator-as-Wrapper (4A)

## Design

The wrapper runs after ReAct/Plan-and-Execute, the deterministic On This Day renderer and optional cloud synthesis, and before the final assistant response is stored in conversation history. It shares the same local Qwen connector but uses a distinct validator prompt and a separate revision prompt. It never calls agent tools or retries an action. Writes (including attempted writes) and executor failure statuses are excluded. The default is enabled; `--disable validator` disables only this wrapper, not Milestone 4's existing historical evidence checks.

| Rule | Deterministic scope | Additional model check |
|---|---|---|
| historical_date | On This Day heading and canonical numbered birth/death event lines must match the requested day and verified event set | Other historical phrasing |
| wikipedia_source | Explicit Wikipedia links in answer and sources must match a successful Wikipedia tool's returned URL; historical answers use the stricter matched event set | Citation relevance |
| recording_membership | Recording URLs, explicitly labeled recording MBIDs (including generic MBID labels in catalog scope) and catalog bare-UUID sources must be in the current-turn catalog recording set (history: matched pairs only) | Title/artist/ID consistency, including unlinked titles |

The Python rules override the model. A positively certified exact recording claim can also override a contradictory model objection. Certificates are narrow: a full single-record title/artist/MBID statement, a fully parsed strict catalog list whose title, artist, IDs and sources match the successful strict search, or a narrow statement of uncertainty that asserts no recording. A valid MBID alone is not a semantic certificate. Unparsed prose remains subject to the model judge. Evidence comes only from successful provider responses and existing historical controller state, not raw user/model text or cloud opinions. Artist/release IDs are not treated as recording IDs if known. No network calls are added to verify URLs or MBIDs; retrieval is the evidence criterion, not proof that every claim is true. Historical date parsing is intentionally scoped to the renderer's format. Model checks are advisory in the sense that errors fail open; they are not independent ground truth.

Model verdict JSON: `{"verdict":"pass|revise|block","rules":[],"reason":"..."}`. A deterministic violation produces a `revise` decision without spending an additional judge call. Python checks every candidate before any model pass. At most two revisions and three checks are permitted. For simple explicit count/title/artist requests matching a single successful strict search, a rejected draft can be rebuilt deterministically from exact matching rows; compound requests and history are excluded. A single exact record claim with a unique matching row can be repaired deterministically, and unsupported citation URLs can be removed without inventing replacements. All revisions are checked again. Literal placeholder revisions and loss of positively certified recording IDs are flagged. Arbitrary free-form revisions can still lose useful information; inspect retention metrics. A block or exhaustion returns `answered_low_confidence` and withholds unsupported generic catalog claims. For deterministic historical answers, a soft model flag with no safe rewrite preserves the checked rendering with low confidence and a warning. A historical hard violation is withheld if it cannot be repaired. No generative rewrite of the historical renderer is permitted.

Exceptions in evidence extraction, judging or revising return the current draft (fail open) and log `validator_error` plus `validator_outcome=fail_open`. A known deterministic mismatch lowers confidence even on fail-open. A failure to judge an otherwise unchecked draft retains its existing status. Therefore a fail-open answer is **not** a validated answer; inspect trace outcomes. The trace logs rule names, attempt counts, decision origin, error type and terminal outcome, not full private listening histories or validator prompts. Evidence supplied to Qwen is bounded; deterministic checks still use all collected IDs and URLs. Only current-turn evidence is collected, so follow-up references to older results may be over-flagged. The wrapper does not certify arbitrary prose, URL truth beyond retrieval, genre, taste, write outcomes, or all music facts.

## Tests and evaluation

From the repository root after copying the complete replacement files:

```bash
uv run pytest -q tests/test_validator.py
uv run pytest -q
uv run python scripts/evaluate_validator.py --out evals/milestone5/offline.json
uv run python scripts/evaluate_validator.py --live --out evals/milestone5/live_fixtures.json
```

The offline fixtures are synthetic and their revision model is scripted. They demonstrate control flow and deterministic enforcement, not live Qwen accuracy. The live fixtures use the actual configured local model to validate the same fixed labeled drafts. They report effective false positives (correct drafts incorrectly flagged by the wrapper), raw model false positives, Python/model disagreements, hard violation counts with/without the wrapper, fail-open counts, withheld/exhausted outcomes and retrieved-ID retention. The synthetic fixture content score separately checks that expected title, artist and recording ID remain in the answer, or that the known-correct limitation is retained. This prevents empty or placeholder answers from being treated as successful corrections. Fixture content scores do not constitute general semantic accuracy. A false-positive rate of zero when every judge failed open is not evidence of accuracy; inspect `failed_to_certify_cases` too. Review `before` and `after` manually for title/artist semantic errors beyond the deterministic rules and note if useful claims were lost. No real personal evidence is included in fixture results.

For actual Qwen output, use the paired same-draft replay probe (read-only catalog requests only):

```bash
uv run python scripts/evaluate_validator.py --live \
  --probe 'Find five verified recordings of Minor Swing by Django Reinhardt. Include recording MBIDs even if fewer than five can be verified.' \
  --out evals/milestone5/qwen_probe.json
```

This obtains a real Qwen agent draft once with validation disabled, then validates that exact draft using the same tool results, avoiding different search runs as a confound. The probe does not force Qwen to hallucinate. If no unsupported claims are caught, report that fact and try another read-only catalog query; do not represent synthetic fixtures as observed hallucinations. The probe has no predefined correctness label, so manual inspection is needed. The JSON contains full answers and may be sensitive; inspect before committing. For the assignment demonstrate one actual caught claim, or explicitly label a controlled fault-injection demonstration as such.

CLI ablation (separate runs, useful for showing the feature flag):

```bash
uv run python src/code/agent.py --local-only --json 'Find five recordings of Minor Swing by Django Reinhardt with recording MBIDs.'
uv run python src/code/agent.py --local-only --json --disable validator 'Find five recordings of Minor Swing by Django Reinhardt with recording MBIDs.'
```

Additional trace events: `validator_model_disagreement` (raw model objection contradicted by a Python certificate), `validator_repair` (deterministic repair, counted against the same revision budget). Trace events: `validator_decision` (attempt 0–2, verdict, rules, origin), `validator_revision` (1–2), `validator_error`, `validator_outcome`. Early returns for invalid calendar dates, unavailable Wikipedia discovery or failed planning occur before the wrapper because no final model draft is produced. The existing `turn_result` records the final status. For example:

```bash
grep -h '"event": "validator_' traces/*.jsonl | tail -n 30
```

## Completion criteria

Implementation and offline tests cover the control-flow checklist. Live fixture results, actual Qwen caught-claim evidence, semantic manual review and the full original regression suite remain to be run on the project machine before marking the milestone fully complete.

## Regression after live diagnostics

The initial live fixture run had 1/4 false positives and three hard-violation cases reduced to zero, but three revisions emitted the literal placeholder `revised answer`. The real probe lost all ten retrieved IDs after the judge incorrectly denied their membership. These results motivated the narrow certificates, deterministic catalog repair and content-quality metrics. They are historical measurements, not results of this updated implementation. The updated offline suite passes 24 standalone tests (one full-agent test is skipped without repository dependencies). The seven scripted fixtures retain the expected content in all seven cases. Repeat the live evaluation before claiming live improvement.
