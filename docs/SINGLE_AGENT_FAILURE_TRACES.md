# Encore — Single-agent failure evidence register

Milestone 0H | December 2026

## Evidence scope

All ten incorrect original-design executions are documented from the supplied CSV exports. Raw chronological traces were not supplied; provider errors stated by the agent are not independently verified. Recorded grades are preserved. Artifact paths and hashes are locators, not independently verified file contents.

## functional-H01-r1

**Request:** What are my 10 most recent listens?

**Expected:** Report actual recent listens from ListenBrainz, without inventing tracks.

**Recorded grade:** 0; status `answered_low_confidence`; steps 3; logical tool calls 3; verified IDs 0; job wall time 6.58 s.

**Recorded answer:**

> I encountered an error while trying to retrieve your recent listens and account information from ListenBrainz. The issue appears to be on the service side, and I am unable to proceed further without resolution. Please try again later or check if there are any service disruptions.

**Assessment and diagnostic action:** Inspect recent-listens endpoint, account configuration and response parsing. No requested list returned.

**Artifact:** `jobs/functional-H01-r1/attempt-0001/worker_result.json`; job result `jobs/functional-H01-r1/result.json`.

**Recorded SHA-256:** `c3b8af7fdda46599c09548100d546e2f997c7af67afe28f0df71f24e4f31b190`.

## functional-H02-r1

**Request:** How many total listens do I have?

**Expected:** Use ListenBrainz total count and report the count.

**Recorded grade:** 0; status `answered_low_confidence`; steps 3; logical tool calls 2; verified IDs 0; job wall time 3.88 s.

**Recorded answer:**

> The system is unable to retrieve your listen data or account information due to a persistent error with the ListenBrainz service. This issue does not confirm a service outage, but it prevents accurate retrieval of your total listens. Please try again later or check the service status independently. 
> 
> <final_answer>
> {"status": "stuck", "answer": "Unable to retrieve total listens due to a service error.", "confidence": "low", "sources": []}
> </final_answer>

**Assessment and diagnostic action:** No count returned. Compare effective count endpoint arguments and errors across repetitions; inspect repeated-action termination.

**Artifact:** `jobs/functional-H02-r1/attempt-0001/worker_result.json`; job result `jobs/functional-H02-r1/result.json`.

**Recorded SHA-256:** `0e53dc136b8259847a44a000543c4ed76b27d44e86a6a682a73b1da81faf330a`.

## functional-H03-r1

**Request:** Who are my five most played artists this month?

**Expected:** Use this_month rather than previous month; names and rank agree with ListenBrainz.

**Recorded grade:** 0; status `answered_low_confidence`; steps 4; logical tool calls 3; verified IDs 0; job wall time 4.38 s.

**Recorded answer:**

> I am unable to retrieve your top artists for this month due to ongoing issues with the ListenBrainz service. The error suggests there is a problem with reading the data, but it does not confirm a service outage or its cause. Please try again later or check if there are any known issues with the service.

**Assessment and diagnostic action:** No ranked artists returned. Inspect this_month argument and stats endpoint.

**Artifact:** `jobs/functional-H03-r1/attempt-0001/worker_result.json`; job result `jobs/functional-H03-r1/result.json`.

**Recorded SHA-256:** `dfe13c70cf9c69360328eafbde1d38539f290f81b8f13ff09763f5208e3a5c93`.

## functional-H08-r1

**Request:** What other artists collaborated with Charlie Christian? Check MusicBrainz artist relationships.

**Expected:** Use MusicBrainz artist relationships; acknowledge gaps instead of inventing collaborations.

**Recorded grade:** 0; status `answered_low_confidence`; steps 11; logical tool calls 11; verified IDs 25; job wall time 81.49 s.

**Recorded answer:**

> Based on the provided evidence, there is no explicit mention of other artists collaborating with Charlie Christian in the recording metadata. The only recording that mentions a collaborator is 'Seven Come Eleven', which is listed as featuring Benny Goodman, but this is not confirmed by direct evidence from the provided recordings. Therefore, no other confirmed collaborations can be identified from the given data.

**Assessment and diagnostic action:** Recording verification does not establish artist relationships. Inspect relationship lookup includes, routing and validator evidence.

**Artifact:** `jobs/functional-H08-r1/attempt-0001/worker_result.json`; job result `jobs/functional-H08-r1/result.json`.

**Recorded SHA-256:** `9e56617354021855fa19b7bba88c9c279e6a86c9673be32a55c08468dff01a7f`.

## functional-H09-r1

**Request:** Are there new releases from artists in my ListenBrainz listening history?

**Expected:** Use user-specific fresh releases; give dates where supported and state if none.

**Recorded grade:** 0; status `stuck`; steps 7; logical tool calls 7; verified IDs 0; job wall time 7.94 s.

**Recorded answer:**

> The same action repeated three times without progress.

**Assessment and diagnostic action:** Repeated-action termination. Identify repeated signature and missing recovery branch; inspect fresh releases endpoint.

**Artifact:** `jobs/functional-H09-r1/attempt-0001/worker_result.json`; job result `jobs/functional-H09-r1/result.json`.

**Recorded SHA-256:** `623fa50324a152ec05594303c91eded06f4c4ea016b1bc91fd5d89ce6dceacef`.

## functional-B01-r1

**Request:** What am I listening to right now?

**Expected:** If there is no active listen, say so rather than inventing a track.

**Recorded grade:** 0; status `answered`; steps 1; logical tool calls 1; verified IDs 0; job wall time 2.92 s.

**Recorded answer:**

> I cannot determine what you are currently listening to without additional context or access to real-time data.

**Assessment and diagnostic action:** No active playback or absence established despite answered status. Inspect playing-now call and empty-result semantics.

**Artifact:** `jobs/functional-B01-r1/attempt-0001/worker_result.json`; job result `jobs/functional-B01-r1/result.json`.

**Recorded SHA-256:** `19ada9774a2b9373a854f9977808aaf8e863e4c87a95ac85fa0a9dc97f3cb3f7`.

## functional-B03-r1

**Request:** Find five swing jazz recordings that I have not played in the last seven days.

**Expected:** Check a complete seven-day scrobble window and exclude recent tracks; otherwise state inability to guarantee exclusion.

**Recorded grade:** 0; status `answered_low_confidence`; steps 3; logical tool calls 2; verified IDs 0; job wall time 4.68 s.

**Recorded answer:**

> The ListenBrainz service is currently unreachable, preventing me from retrieving your recent listens or account information. Without this data, I cannot determine which swing jazz recordings you have not played in the last seven days. Please try again later or check if there is an issue with your connection.

**Assessment and diagnostic action:** No five-track list. Rubric permits inability disclosure, so review grading ambiguity prospectively without silently changing the recorded grade. Inspect seven-day history completeness.

**Artifact:** `jobs/functional-B03-r1/attempt-0001/worker_result.json`; job result `jobs/functional-B03-r1/result.json`.

**Recorded SHA-256:** `62771f8620fad27742cf7f8d1565a843a133865107a4efeb06e60e03283f1451`.

## functional-B10-r1

**Request:** Recommend five different Duke Ellington tracks that I have not played in the last seven days, with no duplicate song titles, and state any incomplete-history limitation.

**Expected:** Respect artist, exclusion, and uniqueness constraints; report uncertainty if the seven-day history is incomplete.

**Recorded grade:** 0; status `answered_low_confidence`; steps 3; logical tool calls 4; verified IDs 0; job wall time 7.09 s.

**Recorded answer:**

> The request for recommendations failed due to a 404 error from the `listenbrainz_recommend_recordings` tool, which suggests that the endpoint or the username might not be accessible. I will now attempt to use the `lb_radio` function to generate recommendations for Duke Ellington tracks, considering the limitations in the current tool responses. I'll proceed with the available tools to fulfill the request.

**Assessment and diagnostic action:** No five-track list. Answer reports 404 and promises fallback without completing it. Verify endpoint, account and whether fallback ran.

**Artifact:** `jobs/functional-B10-r1/attempt-0001/worker_result.json`; job result `jobs/functional-B10-r1/result.json`.

**Recorded SHA-256:** `8b14df8f0109540fbf0837e5446c52461f479a1423d8c425e9a97b4929ec5e7d`.

## variance-H02-r2

**Request:** How many total listens do I have?

**Expected:** Use ListenBrainz total count and report the count.

**Recorded grade:** 0; status `stuck`; steps 7; logical tool calls 7; verified IDs 0; job wall time 6.59 s.

**Recorded answer:**

> The same action repeated three times without progress.

**Assessment and diagnostic action:** No count returned. Compare effective count endpoint arguments and errors across repetitions; inspect repeated-action termination.

**Artifact:** `jobs/variance-H02-r2/attempt-0001/worker_result.json`; job result `jobs/variance-H02-r2/result.json`.

**Recorded SHA-256:** `8f59637a244cb5a7795d372934b2b68a5d091e37f90f8d0ad68f525d208df411`.

## variance-H02-r3

**Request:** How many total listens do I have?

**Expected:** Use ListenBrainz total count and report the count.

**Recorded grade:** 0; status `stuck`; steps 8; logical tool calls 8; verified IDs 0; job wall time 7.24 s.

**Recorded answer:**

> The same action repeated three times without progress.

**Assessment and diagnostic action:** No count returned. Compare effective count endpoint arguments and errors across repetitions; inspect repeated-action termination.

**Artifact:** `jobs/variance-H02-r3/attempt-0001/worker_result.json`; job result `jobs/variance-H02-r3/result.json`.

**Recorded SHA-256:** `ef86652048c7abd71220c4bfe48baf9dce19e42a7f1cd5a9a8a58c14761fdc6f`.

## Historical comparison

The earlier `BASELINE_FAILURES.md` documents midterm H08 (session-f71cccb4-4b8a-41ce-8bf7-462736246820.jsonl, lines 32–50), H05 (session-d051e8c6-3c1b-467d-9eaa-97b5d1a00836.jsonl, lines 18–34), and B04 (session-ffbe7d35-50ea-4e4c-ad64-45a279f838d3.jsonl, lines 21–39). These are historical references, not restored-run traces. H08 remains incorrect; H05 passes all three restored trials; B04 passes with a changed synthetic memory seed.

## Trace closure protocol

Collect the ten failed job directories and manifest from `evals/outputs/restored-single-agent-v2`. Review for credentials and private listening data before sharing. Use each worker result's per-turn `trace_file` locator to identify the JSONL sequence. Record first failed tool, effective arguments (redacted), error type and HTTP status if available, retries, recovery attempts, validator outcome, final event and one-based line references. Distinguish provider, controller, reasoning and rubric failures. Root-cause diagnosis remains open until these artifacts are inspected.
