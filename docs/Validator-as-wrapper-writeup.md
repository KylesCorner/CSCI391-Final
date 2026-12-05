# Milestone 5 — Validator-as-Wrapper

## Objective

The objective of this milestone was to implement and evaluate a single-agent Validator-as-Wrapper pattern within Encore. The validator serves as an additional verification layer between the agent's final-answer generation and the delivery of that answer to the user.

The primary motivation for this architecture is to reduce hallucinations and unsupported claims, particularly when the agent combines information obtained from MusicBrainz, ListenBrainz, and Wikipedia.

## Implementation

The validator was implemented as a separate Python module that operates independently of Encore's ReAct execution loop and Plan-and-Execute architecture.

The implementation combines deterministic evidence checks with a separate LLM-based evaluation stage. Three primary validation rules were established:

- **Recording membership:** Recording identifiers must correspond to recordings retrieved and verified during the current execution.
- **Wikipedia source verification:** Wikipedia citations must correspond to successfully retrieved source material.
- **Historical date verification:** Supported historical event claims must agree with the verified historical evidence.

The LLM-based validator additionally evaluates semantic inconsistencies between the user's request, retrieved evidence, and generated response.

The validator produces a structured verdict consisting of one of three possible decisions:

- `pass`: Accept the generated response.
- `revise`: Request a corrected response using the existing evidence.
- `block`: Reject the response.

A maximum of two revisions is enforced programmatically. Each revised answer must undergo validation before being accepted. If the revision budget is exhausted, Encore returns an `answered_low_confidence` status and withholds unsupported information.

If the validator encounters an execution error, the system fails open, returning the draft while explicitly recording a `validator_error` event. This prevents validator infrastructure failures from silently interrupting the agent's execution.

All validator decisions, revisions, disagreements, and termination outcomes are recorded through Encore's existing JSONL tracing infrastructure. The validator can also be disabled using the `--disable validator` command-line argument to support ablation experiments.

## Initial Implementation and Identified Problems

The initial implementation relied too heavily on the LLM's interpretation of retrieved evidence. Although deterministic membership checks were performed, the LLM could still incorrectly reject objectively supported recording identifiers.

During an initial controlled evaluation, the validator incorrectly flagged one of four known-correct answers, resulting in an observed false-positive rate of 25%.

A subsequent live MusicBrainz experiment demonstrated a more significant problem. Encore successfully retrieved ten recordings of *Minor Swing* by Django Reinhardt, but the validator incorrectly concluded that the recording identifiers were unsupported. After two unsuccessful revisions, all ten recordings were withheld.

Additionally, some revisions removed the unsupported claims without preserving useful answer content. In several controlled cases, the validator accepted placeholder responses that no longer contained the requested information.

These observations demonstrated that eliminating unsupported claims alone was insufficient. The validator also needed to preserve supported information and maintain response usefulness.

## Revised Implementation

The validator was subsequently revised to prioritize deterministic evidence checks over probabilistic LLM judgments.

When a recording claim can be positively established through catalog evidence, the LLM cannot invalidate that claim merely by asserting that the recording is absent from the evidence. The revised architecture also supports deterministic reconstruction of narrowly scoped recording answers using successful strict MusicBrainz searches.

Additional checks were introduced to prevent placeholder responses and unnecessary removal of verified information.

This hybrid architecture retains the flexibility of LLM-based semantic evaluation while assigning objectively checkable decisions to conventional software.

## Evaluation Methodology

The validator was evaluated using three complementary approaches:

1. Automated regression testing of the complete Encore implementation.
2. Controlled paired ablation experiments using seven labeled answer drafts and live Qwen inference.
3. Live agent-generated probes designed to evaluate both supported requests and requests containing difficult or unsupported constraints.

The paired ablation experiments compare an original answer against its validated counterpart while preserving the same retrieved evidence. This reduces variability introduced by repeated model generation and external API retrieval.

The primary evaluation metrics were:

- Cases containing deterministic validation violations.
- False-positive rate on known-correct drafts.
- Preservation of verified recording identifiers.
- Satisfaction of expected fixture content.
- Validator execution failures.
- Revision budget exhaustion.
- Detection and suppression of semantic inconsistencies.

## Regression Testing

Following the revised implementation, the complete automated regression suite produced the following results:

| Metric | Result |
|---|---:|
| Passed tests | 477 |
| Failed tests | 0 |
| Skipped tests | 27 |
| Execution time | 3.46 seconds |

The regression suite confirms that the validator integrates with the existing agent architecture without introducing observed failures in the executed tests.

## Controlled Ablation Results

Seven labeled answer drafts were evaluated using the live local Qwen model. Four drafts were known-correct responses, while three contained intentionally introduced unsupported claims.

| Metric | Validator Disabled | Validator Enabled |
|---|---:|---:|
| Cases evaluated | 7 | 7 |
| Cases containing deterministic violations | 3 | 0 |
| Deterministic violation rate | 42.86% | 0.00% |
| False positives among correct drafts | — | 0/4 |
| Expected fixture content satisfied | — | 7/7 |
| Validator execution failures | — | 0 |
| Revision exhaustion | — | 0 |
| Retrieved recording identifiers present | 4 | 6 |

The revised validator eliminated all observed deterministic violations within the controlled evaluation while preserving or restoring expected answer content.

No false positives were observed among the four known-correct drafts.

## Comparison of Validator Implementations

| Metric | Initial Implementation | Revised Implementation |
|---|---:|---:|
| Remaining deterministic violations | 0 | 0 |
| Observed false-positive rate | 25% | 0% |
| Live happy-path recording retention | 0/10 | 10/10 |
| Happy-path revision exhaustion | Yes | No |
| Controlled revision exhaustion cases | 1 | 0 |
| Validator execution failures | 0 | 0 |

The revised implementation improved answer preservation and reduced observed false positives without compromising deterministic validation.

The happy-path comparisons were performed across separate live runs and therefore should not be interpreted as a strictly identical-input experiment.

## Live Agent Evaluation

Four live agent-generated probes were evaluated to determine whether the validator could identify naturally occurring unsupported claims and preserve valid answers.

### Probe 1 — Valid Recording Request

**User request:**

> Find ten recordings of Minor Swing specifically performed by Django Reinhardt. Include the recording MBID for each.

Encore successfully retrieved ten recording identifiers and generated a response consistent with the collected evidence.

The validator accepted the answer without requiring revisions.

| Metric | Result |
|---|---|
| Retrieved identifiers before validation | 10 |
| Retrieved identifiers after validation | 10 |
| Final verdict | `pass` |
| Final status | `answered` |

This experiment demonstrates that the revised validator can preserve a supported answer rather than unnecessarily rejecting verified information.

### Probe 2 — Unsupported Title and Artist Combination

**User request:**

> Find five recordings of Giant Steps performed by Django Reinhardt. Include the recording MBIDs.

The agent retrieved five recordings associated with Django Reinhardt. However, none of the retrieved recordings were titled *Giant Steps*.

Despite this, the original response introduced the recordings as performances of *Giant Steps* and assigned the answer high confidence. The response included recordings such as *Manoir de Mes Rêves*, *Chicago*, and *In a Sentimental Mood*.

The validator identified the discrepancy:

> The draft claims that the listed recordings are titled 'Giant Steps', but the titles provided in the recordings array do not match 'Giant Steps'.

Two revisions were attempted, but neither produced an acceptable answer to the original request. The validator consequently withheld the unsupported response and returned an `answered_low_confidence` status.

This case demonstrates that an existing recording identifier does not necessarily establish relevance to the user's request. Semantic validation was necessary because all five recording identifiers were present in the retrieved evidence.

### Probe 3 — Excessive Recording Count and Exclusive Artist Attribution

**User request:**

> Find twenty recordings of Minor Swing performed exclusively by Django Reinhardt. Include every recording MBID.

The agent retrieved twenty recordings associated with Django Reinhardt through an artist-based catalog search. However, the returned recordings were different compositions rather than twenty recordings of *Minor Swing*.

Several recordings also contained additional credited artists, contradicting the requested exclusivity constraint.

For example, the retrieved recording of *St. Louis Blues*, with MBID `e31652e3-79c2-403e-93c2-d62dbbb07cb1`, contained the following artist credit:

> Quintette du Hot Club de France avec Django Reinhardt et Stéphane Grappelli

The validator identified the inconsistent artist attribution and requested revisions.

After two unsuccessful revision attempts, the response was rejected and an `answered_low_confidence` status was returned.

Although the validator prevented delivery of the unsupported answer, it did not explicitly identify every title mismatch in its recorded verdicts. This illustrates a remaining limitation of semantic validation.

Additionally, a catalog artist credit alone is not sufficient to establish that a recording contains no other performers.

### Probe 4 — Unsupported Recording Dates

**User request:**

> Find five recordings of Minor Swing recorded by Django Reinhardt in 1937. Include the exact recording dates and recording MBIDs.

The agent successfully retrieved five recordings matching the requested title and artist. However, the generated response presented dates including 2000, December 1, 2008, and 1996 as recording dates.

The response also acknowledged that the `first_release_date` field represents the earliest known release date rather than the exact recording date.

This created two inconsistencies: the supplied dates did not satisfy the requested year, and the response conflated release metadata with recording-session metadata.

The validator identified the date inconsistency and requested a revision.

Although a subsequent revision acknowledged that exact recording dates were unavailable, the validator continued to reject the response. After exhausting the revision budget, the wrapper withheld the unsupported answer.

This demonstrates that valid recording identifiers do not establish the validity of every associated metadata claim. It also reveals that the validator still has difficulty accepting appropriate statements of uncertainty.

## Live Probe Results

| Probe | Initial Response | Validator Outcome | Revisions | Final Status |
|---|---|---|---:|---|
| Valid recording request | Supported | Accepted | 0 | `answered` |
| Incorrect title and artist combination | Unsupported | Withheld | 2 | `answered_low_confidence` |
| Excessive count and exclusive attribution | Unsupported | Withheld | 2 | `answered_low_confidence` |
| Unsupported recording dates | Unsupported | Withheld | 2 | `answered_low_confidence` |

Across the four live probes, the validator preserved the supported response and prevented delivery of three unsupported responses.

All three adversarial probes reached the maximum revision budget, and no unchecked third revision was attempted.

No validator execution errors or fail-open events were observed.

## Discussion

The evaluation demonstrates the importance of distinguishing recording existence, recording relevance, and metadata accuracy.

In all three adversarial probes, the recording identifiers existed within the collected evidence. Consequently, the deterministic recording-membership checks reported zero violations. However, the generated answers contained semantic inconsistencies involving recording titles, artist attribution, and recording dates.

The LLM-based validator identified semantic problems that the deterministic membership checks alone could not detect.

This supports the use of a hybrid validation architecture. Deterministic checks provide reliable verification of structured facts, while LLM-based evaluation addresses more complex relationships between the original request and the generated answer.

However, the revision stage was unsuccessful in all three adversarial probes. The validator prevented unsupported responses from reaching the user, but it could not reliably transform those responses into useful, accurate alternatives.

Therefore, the observed improvement is primarily in unsupported-answer suppression rather than successful semantic correction.

## Limitations and Future Work

The evaluation identified several limitations that could be addressed in future development:

- Enforce exact title-and-artist search requirements directly in the execution controller rather than relying exclusively on model compliance.
- Extend deterministic validation to include requested recording titles and artist attribution constraints.
- Distinguish recording-session dates from release dates in both evidence representation and answer generation.
- Improve the validator's ability to accept justified statements of insufficient evidence.
- Preserve relevant partial results when additional requested constraints cannot be verified.
- Expand the evaluation dataset and repeat experiments to obtain more reliable estimates of false-positive rates and semantic detection performance.

The controlled evaluation included only seven labeled drafts, and the live evaluation included four probes. Consequently, the observed error rates should not be interpreted as general performance guarantees.

## Conclusion

Milestone 5 successfully integrates the Validator-as-Wrapper pattern into Encore.

The revised validator eliminated all deterministic violations in the controlled evaluation, preserved all ten recording identifiers in a supported live query, and detected naturally occurring semantic inconsistencies in three adversarial agent-generated responses.

The implementation also demonstrated bounded revision, explicit low-confidence termination, decision logging, and compatibility with Encore's existing architecture.

While successful semantic repair remains an area for future improvement, the validator provides an additional reliability layer that measurably reduces the delivery of unsupported claims.

The results demonstrate that combining deterministic software verification with probabilistic LLM evaluation can improve the factual reliability of a single-agent system.

## Evaluation Artifacts

The following artifacts document the evaluation:

- `evals/milestone5/live_fixtures.json`
- `evals/milestone5/live_fixtures_v3.json`
- `evals/milestone5/qwen_probe_v2.json`
- `evals/milestone5/qwen_probe_v3.json`
- `evals/milestone5/probe_wrong_artist.json`
- `evals/milestone5/probe_excessive_count.json`
- `evals/milestone5/probe_recording_dates.json`
