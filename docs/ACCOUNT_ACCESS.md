# Configured-account read regression

## Evidence

The direct provider test returned a valid token, the configured username, and an existing playlist. The failing agent traces instead showed a `listening` route for a playlist-list request and a `none` route for an identity question, with plain-text termination and no tool calls. Both context projections were below the working-memory trigger; no compression was performed.

## Implementation

- `account_access.py` provides a narrow, full-string intent recognizer for simple own-account playlist listings and account identity/authentication questions. It is not a general natural-language parser; compound requests, writes, filters, and requests about other users stay on the regular model-driven route.
- For a recognized online request, `agent.py` selects only the matching read-only tool. The existing ReAct loop executes the registered tool and then a deterministic `final_answer`. The model, cloud and generative validator are not called for this bounded path. Existing step/tool budgets still apply. Normal operations use the existing approval and verification gates.
- `get_account_info` uses the existing `BrainzTools.validate_listenbrainz_token` method. Its output distinguishes the configured username, authenticated username, missing token, invalid token and account mismatch. It never returns the token or unrelated provider response fields. Failures are not proof of invalid credentials.
- `find_playlists` uses its existing configured-account default, with `limit=25` for simple list requests. It examines only the first metadata page. It does not claim to list every playlist or read playlist tracks.
- `router.py` explicitly includes playlist reads and account information in the library domain. The active versioned prompt `system_v3.md` explains configured-account resolution; `system_v2.md` is preserved unchanged. Account guidance is no longer appended to the loaded prompt at runtime, so base procedural provenance remains accurate. General requests still rely on model routing and tool selection.
- Narrow live account reads and turns calling `get_account_info` skip episodic indexing. Existing stored episodes are not modified. This fix does not solve general episodic factual-validation failures.
- Offline fixture mode is not given live account reads. Working-memory compression, existing memory stores, and history-specific workflows are preserved.

## Verification

Run:

```sh
uv run pytest -q tests/test_account_access.py
uv run pytest -q
```

The standalone suite covers exact reproduction prompts, non-interception of writes and compound requests, token absence, invalid or mismatched account status, failure reporting, output field filtering, tool selection, and listing bounds. The full-agent test uses synthetic provider responses with the real ReAct and registry; no actual ListenBrainz call is made by the test.

For live acceptance, start a new interactive session with the same settings:

```sh
uv run python src/code/agent.py --mode online --local-only --working-memory --semantic --episodic --interactive --debug
```

Ask the two original requests. Each should show the appropriate read tool and `final_answer`, `Steps: 2`, and no approval or model calls. The trace should have `route.reason=configured_account_read` and `account_read_config.method=deterministic_read_only`. Episodic indexing should be skipped. These reads do not exercise working-memory compression because they bypass model inference.

Do not place credential values in test fixtures, trace snippets or the repository.
