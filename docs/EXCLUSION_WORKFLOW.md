# 0I-D.1 — Staged seven-day exclusion workflow

## Live acceptance failure

A live single-agent run of `Find five recordings that I have not played in the last seven days.` finished `answered_low_confidence` in 10 ReAct steps. It made 14 reported Ollama inferences (56.382 s summed inference elapsed time, 104,992 reported prompt tokens and 4,912 generated tokens). These are inference metrics, not whole-turn wall time or unique context tokens. The model supplied invented-looking MBIDs and the username `configured_user`, encountered three 404s on history checks, searched an empty query and then `*`, and submitted provider labels rather than recording sources. The mandatory gate correctly withheld the uncertified answer. This is a task-fulfillment failure, not a failure of fail-closed enforcement. No claim about general provider availability follows from these 404s.

## Controller contract

For the existing recognized own-account seven-day request class, routing is explicit and read-only. Only candidate discovery requires inference. Discovery can select personalized recording recommendations or a meaningful catalog search; artist-only discovery must resolve an artist ID before catalog retrieval. The model is not offered verification, history-check, write or final-answer tools during discovery. Malformed, repeated, wildcard-only and unsupported discovery actions are rejected before dispatch. Account-scoped discovery is bound to the configured account; a model-provided username cannot redirect the operation. Recommendation responses reporting a different account are not used as candidate evidence.

At most three discovery actions are permitted, with at most one recommendation call. A successful nonempty discovery batch triggers verification of only its provider-returned IDs. For five requested recordings the oversampling bound is ten candidates; larger requests have a 25-candidate cap. The controller checks only canonical verified title/artist/MBID records, and binds the history read to the configured account. The current-turn certificate join selects eligible IDs in discovery order. It supplies those IDs to final_answer; the original mandatory evidence gate still reconstructs the final text and sources. A missing or incomplete history check yields a partial or withheld answer. There is one verification batch and one logical history check; transport and pagination limits still apply. ReAct retains its original step and logical tool-call budgets.

The generative validator is skipped only for this mechanically rendered request class. No claims of preference persistence, remote mutation, actual playback absence or independently verified genre suitability are introduced. The workflow stores only the user request and final answer in active conversation history; the live account-state result is not summarized into persistent episodic memory. Existing validator/recovery behavior outside this workflow remains unchanged. The code contains no new regex imports or pattern matching.

## Limits and acceptance

Genre, artist identity selection and musical relevance depend on discovery choices; the gate certifies recording identities and reported scrobble exclusion, not genre suitability. A single discovery batch may be insufficient (including when all candidates are recent), in which case fewer records are returned without silently relaxing the constraint. Missing/invalid account configuration is fail-closed. A failed initial recommendation operation can still leave low confidence even if later discovery succeeds, under the existing failure ledger. No whole-repository or live account success is claimed from synthetic testing.

Run:

```bash
uv run pytest -q tests/test_exclusion_workflow.py tests/test_recovery_and_exclusion.py tests/unit/test_react_loop.py
uv run pytest -q
uv run python src/code/agent.py --local-only --debug 'Find five recordings that I have not played in the last seven days.'
uv run python src/code/agent.py --local-only --debug --disable validator 'Find five swing jazz recordings that I have not played in the last seven days.'
```

A successful direct-discovery run has four ReAct steps: discovery, verify_recordings, listenbrainz_check_recent_recordings, final_answer. A named-artist lookup or fallback needs additional discovery steps. The trace records recent_exclusion_workflow and recent_exclusion_gate events. Count and exclusion evidence must be verified rather than inferred from status alone. Preserve the frozen v1 grades and rerun the corrective benchmark only after acceptance.

## 0I-D.2 — Recommendation endpoint compatibility

The first live D.1 acceptance run reached the configured-account recommendation endpoint but failed its legacy `artist_type=top` confirmation check. The actual returned type was not recorded; the log cannot distinguish an absent type from a different type. The current official [recommendation API documentation](https://listenbrainz.readthedocs.io/en/latest/users/api/recommendation.html) lists `count` and `offset` as request parameters, not the older `artist_type` selector. For this unfiltered candidate-discovery stage, the controller therefore removes the selector from the offered schema and strips it if emitted anyway. The provider's returned type is retained by the adapter, not relabeled; explicit type requests elsewhere still use the original strict confirmation contract. Discovery must honor the user's musical constraints, so unfiltered recommendations are not a substitute for a specific artist, genre, title or explicit recommendation-type request.

If a recommendation returns no usable candidates and the next model decision is invalid, the controller permits one correction within the existing three-discovery-inference cap. No invalid action is dispatched, and no provider retry, write permission, account substitution or weakening of the final exclusion certificate is introduced. If correction fails, it still abstains. The same verification and complete-window history check are mandatory.

Regression coverage includes an actual recommendation adapter with synthetic responses returning `raw`, `similar`, or no type; a model emitting the old `top` selector; recovery after an invalid fallback; and fail-closed exhaustion. These tests establish the adapter/controller contract, not live provider availability. Re-run the exact D.1 live request before marking exclusion acceptance complete.
