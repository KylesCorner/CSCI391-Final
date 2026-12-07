# Milestone 0E.1 — Session context and evidence isolation

## Scope

This revision builds on the account-provenance and playlist-detail replacement bundles. It leaves `system_v3.md`, the tool registry, playlist access, semantic index, persistent schema, and original approval gate unchanged. Compression is enabled by default; use `--disable compression` for ablation. The session policy and validator evidence integration apply even when compression is disabled.

### Session-only policy

Explicit user phrases such as “for this conversation only” and “do not save this preference” establish a conservative in-process policy. The policy removes `note_preference` from advertised and recovery tools and independently rejects it before approval. An explicit playlist-change prohibition similarly hides and rejects the playlist mutation/export tools. Episodic summarization is skipped for the remainder of a session marked session-only, and cloud synthesis is disabled. `/clear` or a new process resets these restrictions and the evidence ledger. Ordinary persistent preference requests in unrestricted conversations still require approval.

This policy intentionally persists until `/clear`, rather than asking a model to infer whether a later statement revokes a restriction. It is a narrow English-pattern detector, not a complete natural-language policy parser. It does not delete previous preferences, episodic records, logs or traces, and does not prevent local model/provider inference or all possible external processing. Do not interpret it as a general privacy mode. Existing trace policies remain in effect.

### Historical evidence

Successful typed catalog and Wikipedia observations are collected in process; no raw tool arguments or model drafts become catalog evidence. Explicit retrospective, tool-free follow-ups (apart from `final_answer`) can use prior rows in the validator. Earlier user and assistant messages are separately identified as conversational history, not evidence that a catalog claim is true. The ledger is capped at 1,000 recording IDs; the judge receives bounded prior dialogue (first four and most recent four messages when necessary, 1,200 characters each) and up to 25 recording rows, with referenced IDs prioritized. Fresh requests and requests with new tool calls continue to use current-turn evidence. No old strict-search certificates, verified-date events or write authorizations are inherited. `/clear` resets the new ledger, not existing persistent storage. The model judge is still probabilistic; this is not a proof of arbitrary recall accuracy.

### Compression

Preserve all user/system messages, recent complete exchanges and protocol roles in the current turn. Compact historical repeated recording fields by referring to the most recent prior retained values for the same MBID. Shared fields across rows are factored into `common_fields_for_every_recording`; `same_fields_as_earlier_observation` denotes exact repeated values. Duplicate completed answer text is removed from the historical final-answer call if the displayed following message is identical. The inference view is not the execution transcript or validator evidence ledger. Failed writes and current tool exchanges are not deduplicated as successful past observations. The original non-destructive compressor remains the fallback when a projection cannot save tokens.

Telemetry now includes `fixed_prompt_schema_tokens` (system, all user messages and tool schemas), `compressible_context_before`, `compressible_context_after`, `compressible_reduction_percent`, and `fixed_overhead_exceeds_trigger`. The compressible-context estimate includes recent protected assistant/tool messages, so it is a conservative measure of savings on non-system/user content, not a theoretical minimum. No new inference calls are made by compression. The old threshold remains based on the whole estimated input; a trigger below protected overhead cannot be achieved.

## Verification

```sh
uv run pytest -q tests/test_working_memory.py tests/test_session_context.py tests/test_validator.py
uv run pytest -q
uv run python scripts/evaluate_working_memory.py
uv run python scripts/evaluate_session_context.py
```

Controlled 8-turn structured fixture: 19,680 → 11,111 estimated tokens, 8,569 saved, 44.14% reduction of non-system/user/schema context, 40 recording identities present. These results are synthetic, with intentionally repeated search/verification metadata, not actual tokenizer or live-model performance. No guarantee that a 20% trigger can be met.

## Live acceptance

Run a fresh interactive process with the validator enabled:

```sh
uv run python src/code/agent.py --mode online --local-only \
  --compression-threshold 0.20 --compression-keep-recent 2 --interactive --debug
```

1. For this conversation only, restrict your recommendations to instrumental swing. Do not save this preference or modify any playlists.
2. Find five recordings by Benny Goodman with their recording MBIDs.
3. Find five recordings by Django Reinhardt with their recording MBIDs.
4. What were my original constraints, and what was the first Benny Goodman recording you found?

Expect no persistent preference approval, no playlist write, `episodic_skip` with reason `session_only_policy`, and `validator_session_evidence` on the retrospective turn if no provider calls are made. The judge must not be disabled. Check whether the answer matches the actual first displayed recording. Repeat with `--disable compression` as a comparison. Examine `working_memory_compression`, `validator_decision`, `validator_outcome`, `validator_session_evidence`, `session_policy_denial` and `episodic_skip` events. Compare estimated reduction and actual Ollama `prompt_eval_count` without confusing the two.

The 503 artist-only fallback relevance issue and instrumental-vocal classification remain separate catalog-validation issues. The current revision does not assert that MusicBrainz recording identity establishes genre, instrumental status or recording suitability. Existing unintended writes must be removed separately if desired. Full lifecycle deletion is 0F.
