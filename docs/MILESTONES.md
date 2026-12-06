# Encore Ensemble — Assignment-Aligned Milestones

**Course:** CSCI 391 — Agentic Artificial Intelligence, Fall 2026  
**Project:** Encore Ensemble — *From Soloist to Band*  
**Final submission:** **Wednesday, December 9, 2026, at 5:20 p.m.**  
**Checkpoint 2:** **Tuesday, December 1, 2026**  
**Assignment:** *CSCI 391 — Final Project: Encore Ensemble* (provided course handout)

> **Status convention:** `[x]` means demonstrated in our work together, `[ ]` means not yet verified against the assignment. A working API smoke test is **not** the same as satisfying the graded MCP or agent requirements. All earlier submission/checkpoint dates should be verified against your instructor's feedback; passing those dates does not imply the requirements were completed.

## Project focus and proposed choices

**Proposed feature:** Appendix A, **Idea 9 — On This Day**, a daily music-history playlist. Encore finds historical music events, supports them with Wikipedia sources, maps the artists/songs to verified MusicBrainz recordings, and optionally filters/ranks by ListenBrainz preferences. **Confirm that this is the idea approved by your instructor.** The assignment describes Idea 9 using the reference **time** server **plus Wikipedia MCP**. Your current implementation has Wikipedia MCP and local time/date handling; confirm whether a time MCP server is also expected for an exact Idea 9 implementation.

**Recommended pattern combination (provisional until you cite real failures):**

| Required area | Proposed choice | Failure this is intended to address | Why it fits |
|---|---|---|---|
| Part 2 — Planning | **2A Plan-and-Execute** | Multi-part requests skip historical verification or fail to finish the requested playlist | Explicit, code-readable steps with completion criteria, revisions, and stall detection |
| Part 4 — Single-agent | **4A Validator-as-Wrapper** | The agent includes unrelated recordings or unsupported Wikipedia facts | Check title/artist/date/source constraints before final response |
| Part 5 — Multi-agent | **5B Pipeline** | Research, catalog matching, and curation contaminate each other's context or fail midway | Dedicated research → matching → curation agents, Pydantic contracts, durable checkpoints |

**Important:** These choices do not earn full credit without (1) a cited baseline or deliberately induced failure and (2) an ablation demonstrating what the chosen pattern changes. A router–executor split is not a qualifying single-agent pattern; plain ReAct is not a qualifying new planning pattern. Plan-and-Execute cannot be paired with the scratchpad option. The assignment's *central rule* is to justify patterns from failure modes, not preference.

## Milestone 0 — Preserve midterm guarantees and baseline

**Priority:** Critical prerequisite · **Rubric:** contributes to remaining baseline requirements and all comparisons.

- [ ] Identify the submitted midterm revision; keep a working copy of it and its evaluation assets.
- [ ] Verify `online` **and** `offline` modes and `python -m pytest tests/unit`.
- [x] Restore or preserve the midterm **bounded ReAct loop**, Lab 4 router, `ToolResult` contract, approval gate and **verify-before-write** checks.
- [ ] Restore or preserve **all four memory stores**, working-memory compression, `--forget` (extended to delete checkpoints), and the five required run statuses.
- [x] Recover `results.csv` from the **midterm 30-request set** and **at least five baseline session traces**.
- [x] Select **three concrete failures**, each with request ID and trace line (planning, single-agent, multi-agent). Induce documented failures if the original traces do not contain them.
- [ ] Record each failure, diagnostic question, chosen pattern, and why prompting or a simpler solution is insufficient in **Workbook Section A**.

**Done when:** The new rewrite does not discard midterm guarantees, and baseline traces/results exist for before–after comparisons. This is particularly important because the current rewrite began as a clean new architecture rather than a verified extension of the submitted midterm.

## Milestone 1 — LLM and API connectivity (foundation, not rubric completion)

- [x] Local Ollama (`qwen3:8b`) responds through `llm.py`.
- [x] Commercial OpenAI API connection and generation smoke test work.
- [x] MusicBrainz / ListenBrainz client and tool layer created; provider tests developed.
- [x] Wikipedia MCP client launches and discovers the third-party server's tools; subsequent unit tests were reported passing.
- [ ] Verify that the **final submitted model configuration** is approved under the course AI-use/model policy. The handout explicitly references **OpenRouter** models for Encore/evaluation; your current OpenAI direct API configuration differs.
- [ ] Confirm all model/API configurations are reproducible without exposing credentials.

**Done when:** The dependencies and local/remote endpoints are usable and their usage complies with course requirements. This milestone is necessary groundwork, not a substitute for Parts 2–5.

## Milestone 2 — Assignment-compliant MCP client (Part 3 client, 10 points)

- [x] Review the source code of `wikipedia-mcp`; pin **exact version/commit** and document what filesystem, network, and credentials it can access. See [MCP review](MCP_CLIENT.md).
- [x] Justify the **stdio** transport and show **initialize → `tools/list` → `tools/call`** through MCP Python SDK `ClientSession`.
- [x] Log negotiated protocol version, server name, and server version in traces.
- [x] **Discover schemas at runtime** and convert allowed discovered tools to Ollama's function format. Do **not** substitute a manually maintained schema copy for discovery.
- [x] Enforce a **2–4 tool allowlist**; all others must be hidden from the model. Append a **“do not use this when …”** sentence to each allowed tool's exposed description.
- [ ] Add a new domain to the existing Lab 4 router enum (such as `history` or `context`) with validated fallback routing. **Local history enum, validated fallback and route filtering implemented; original Lab 4 router absent, compatibility not verified.**
- [x] Convert every MCP reply into the midterm `ToolResult` contract; distinguish **input**, **transient**, and **fatal** failures. Never treat an error as an empty successful result. **Typed local contract/categories implemented; original midterm contract absent, compatibility not verified.**
- [x] Implement a hard `tools/call` timeout with cancellation; retry transient **read** failures at most once with backoff; never blindly retry writes.
- [x] Treat MCP content as **untrusted data** in delimited context; do not let it issue instructions or directly update memory. **Context separation and hidden-tool rejection tested; no claim of universal model injection immunity.**
- [x] Add `mcp_init`, `mcp_list`, and `mcp_call` JSONL events, including sanitized arguments, tool, server, status/error category, and elapsed time.
- [x] Record representative tool fixtures so **unit tests run with the server disconnected**.

**Done when:** MCP is safe, discoverable, scoped, observable, and testable offline—not merely connected.

## Milestone 3 — User-facing On This Day feature (Part 3 feature, 10 points)

- [x] Define **three golden user requests and expected outcomes before implementation**. Include at least one cross-provider request.
- [x] Use an MCP Wikipedia tool **and** existing MusicBrainz/ListenBrainz tools **within the same agent session**.
- [x] Retrieve date-relevant music events/releases; attach Wikipedia source URLs and verify dates rather than trusting keyword matches.
- [x] Resolve artists and recording titles to **verified MusicBrainz MBIDs**; detect duplicates and uncertain associations.
- [x] Optionally filter or rank tracks using ListenBrainz history/preferences; do not claim personalization without evidence.
- [x] Return a user-facing history explanation and playlist/recording list, and say when no defensible match exists.
- [x] Handle three golden requests, wrong dates, missing records, disconnected MCP, and a **prompt-injection fixture** where malicious text is treated as data.
- [x] Demonstrate the feature cannot be reproduced using only the midterm's original tool set.

**Suggested golden requests (refine into checkable fixtures):**
1. “What happened in music history on November 21? Give me two sourced events and related verified recordings.”
2. “Find music-history events on January 23 involving jazz musicians and connect one to a MusicBrainz recording.”
3. “Build an On This Day playlist based on my ListenBrainz tastes; omit any event without a reliable date or recording match.”

**Done when:** A real demo includes MCP + MB/LB in one session and can show the source URL and recording MBID for every claim/track.

## Milestone 4 — Planning pattern (Part 2, 14 points)

**Recommended: Plan-and-Execute (2A), conditional on your failures.**

- [x] Log a separate `plan` event containing a **numbered Markdown plan** with `[ ]`, `[x]`, and `[!]` markers.
- [x] Make every step name the likely tool, rough input, and **measurable completion criterion** (not vague sub-goals).
- [x] Parse plan state in Python; enforce per-step budgets and update/reinject the plan every iteration.
- [x] Handle unmet dependencies, missing results, and failed tool calls through plan revision.
- [x] After **three attempts** without completion, mark `[!]` and revise or escalate rather than looping forever.
- [x] Capture a trace where the plan **revises after failure**, addressing the motivating baseline trace.
- [x] Support `--disable planning` for a controlled ablation against baseline ReAct.

**Done when:** A complex music-history request completes the verified steps, and a trace shows a meaningful revision after a failure.

## Milestone 5 — Single-agent pattern (Part 4, 12 points)

**Recommended: Validator-as-Wrapper (4A).**

- [x] Implement a code-enforced final-answer validator with **one to three checkable rules**, such as correct date, verifiable Wikipedia URL, and recording membership in a verified MBID set.
- [x] Have a separate validator prompt and structured verdict: `pass | revise | block`.
- [x] Cap revisions at **two**; a third unchecked attempt must never occur.
- [x] **Fail open** on validator failure, return the draft, and log `validator_error`.
- [x] After revision exhaustion, return `answered_low_confidence` or escalate.
- [x] Track false positives: correct happy-path answers incorrectly flagged.
- [x] Log validator decisions; implement `--disable validator` for ablation.
- [x] Show a concrete case where validation catches a claim that Qwen would otherwise have presented.

**Done when:** The validator measurably reduces unsupported facts/recordings without silently hiding its own failures.

## Milestone 6 — Multi-agent pipeline and shared infrastructure (Part 5, 12 + 8 points)

**Recommended: Pipeline (5B)**, with at least **two genuine choose–act–observe loops** (separate functions alone do not qualify).

- [ ] Implement focused agents, for example `HistoryResearchAgent → RecordingMatcherAgent → PlaylistCuratorAgent`.
- [ ] Give each agent a distinct short system prompt, limited tool set, and typed input/output contract.
- [ ] Define **Pydantic messages with `version`**; validate **on send and receive** and trace malformed-message rejection.
- [ ] Store each stage's output durably (SQLite or JSON), keyed by `run_id` and stage.
- [ ] Implement `--resume <run_id>` from the **first failed stage**, without replaying finished work or making duplicate playlist writes.
- [ ] Encode required/optional agent failure rules **in code and README**; optional failure returns partial evidence and a logged error.
- [ ] Enforce **one shared run-level step budget**; exhaustion becomes `budget_exceeded`, not cascading retries.
- [ ] Document a **DAG** topology; explicitly designate the sole approval requester and sole episodic-memory writer.
- [ ] Log `agent_msg`, `checkpoint`, and `resume` events with `run_id`, `agent`, and `stage`.
- [ ] Add `--disable multi_agent` comparing the pipeline to the best functioning single-agent implementation.
- [ ] Demonstrate a process interrupted mid-stage and resumed without rerunning completed stages.

**Done when:** Pipeline boundaries reject bad messages, recovery works, and an ablation can say whether specialization actually helped.

## Milestone 7 — Observability, reliability, and safety (Part 7 plus baseline obligations)

- [ ] Preserve **one JSONL trace per session** in `traces/`; no secrets, credentials, or private listening data.
- [ ] Keep midterm events (`llm_call`, `tool_call`, `route`, `approval`, `memory_read`, `memory_write`, `compress`, `final`) and add `plan`, `plan_update`/`reflection`, `validator`, `mcp_*`, `agent_msg`, `checkpoint`, `resume` as relevant.
- [ ] Include `run_id`, `agent`, `stage`, `plan_step`, `verdict`, MCP server/version/protocol when applicable.
- [ ] Extend `--inject <file.json>` to support **`mcp_crash_after`** and record graceful degradation after an MCP process stops.
- [ ] Demonstrate an MCP prompt-injection response is not followed as instructions; approval is never bypassed.
- [ ] Verify all midterm writes still require approval; **verify-before-write** and idempotent resume remain intact.
- [ ] Extend `--forget` to clear associated checkpoints as required by the rubric.
- [ ] Keep `checkpoints/`, `.env`, credentials, memory databases, and private artifacts out of Git.

**Done when:** At least **six submission traces** demonstrate the requested successes, errors, injections, and resumption.

## Milestone 8 — Required evaluation (Part 8, 10 points)

- [ ] Rerun the **same midterm 30-request evaluation set**; explain accuracy drops of more than two requests.
- [ ] Create **10 new MCP-feature cases** with expected outcomes defined beforehand: **4 happy**, **3 boundary**, **3 failure** (including MCP down and injection); include the three golden cases.
- [ ] For **each of the three patterns**, run **at least five targeted requests ON and OFF** via `--disable`.
- [ ] Compare correctness, latency, tool-call count, and cost; for multi-agent OFF use the strongest single-agent configuration.
- [ ] Perform an `mcp_crash_after` run and a mid-stage multi-agent process kill followed by `--resume`.
- [ ] Keep the old `results.csv` columns in order and append:

  `config, agents, mcp_calls, mcp_errors, plan_revisions, reflections, validator_revisions, resumed, escalations, overrides`

- [ ] Produce a concise **ablation table**, cite trace lines, and document cases where the more complex pattern made things worse.

**Done when:** Evidence—not demonstrations alone—supports each pattern choice. The rubric explicitly accepts honest negative results.

## Milestone 9 — Workbook, README, and deliverables (Part 1 + submission components)

- [ ] Complete **Workbook A**: pattern selections, diagnostic questions, concrete request IDs/trace lines, simpler-alternative arguments, professor sign-off.
- [ ] Complete **Workbook B**: trace-line evidence for plan revision, MCP discovery, crash, injection, validator, malformed messages, resume, and graceful degradation.
- [ ] Complete the remaining workbook sections including **D**, which is graded in lieu of live Q&A.
- [ ] Write `README.md` covering launch commands, known limitations, chosen patterns and reasons, pinned/reviewed MCP server, transport, allowlist, fault policy, and topology diagram.
- [ ] Include `prompts/` with each agent prompt and a **prompt changelog**.
- [ ] Assemble code, unit fixtures, **at least six traces**, evaluations, `results.csv`, ablation table, complete workbook, slides PDF, and recording in the submission.
- [ ] Audit secrets and private data before uploading or committing the final repository/zip.

**Done when:** Someone can reproduce the final system and verify each cited requirement from its trace or test artifact.

## Milestone 10 — Recorded presentation (Part 10, 12 points)

**Format:** screen + voice; **10 minutes maximum**, **10 slides maximum plus terminal**; demo must be **one uncut take**.

- [ ] **1.5 min:** Show three actual baseline failures and motivating trace lines.
- [ ] **2 min:** Explain topology, planner, validator, MCP boundary, and why this is truly multi-agent.
- [ ] **4 min uncut:** Run the feature with `mcp_call`, planning, `agent_msg`, and approval-before-write trace evidence visible. Demonstrate MCP loss or an agent failure and graceful degradation/`--resume`.
- [ ] **1.5 min:** Show the regression result and three-pattern ablation table.
- [ ] **1 min:** State one pattern you'd remove and why.
- [ ] Record with readable terminal text and audible narration; **do not show `.env` or keys**.
- [ ] Include the written Workbook Section D answers.

**Done when:** A reviewer can observe real tool use and the failed/recovered path without a cut in the demonstration.

## Assignment dates and delivery order

| Date | Required course checkpoint | Project action |
|---|---|---|
| **Nov 13, 2026** *(past)* | Idea choice/proposal, MCP tool list and successful call | Verify submission and instructor approval/status |
| **Nov 19, 2026** *(past)* | Checkpoint 1; Workbook A sign-off, MCP client via `ToolResult`, planning pattern demonstrated | Address anything missing with instructor immediately |
| **Nov 20–30** | Build the feature, single-agent pattern, multi-agent skeleton | Focus on **Milestones 0, 2, 3, 4, 5, 6** |
| **Dec 1, 2026** | **Checkpoint 2:** end-to-end feature, single-agent pattern, typed multi-agent skeleton and checkpoints | Have runnable demo and traces |
| **Dec 2–8** | Fault tolerance, fault injection, evaluations, ablations, workbook, recording | Finish **Milestones 7–10** |
| **Dec 9, 2026, 5:20 p.m.** | **Final submission** | Submit code, traces, evaluation, workbook, slides PDF, and recording |

## Grading rubric / where the points are

| Course component | Points | Relevant milestone(s) |
|---|---:|---|
| Part 1 — pattern justification | 8 | 0, 9 |
| Part 2 — planning | 14 | 4 |
| Part 3 — MCP client | 10 | 2 |
| Part 3 — MCP feature | 10 | 3 |
| Part 4 — single-agent pattern | 12 | 5 |
| Part 5 — multi-agent pattern | 12 | 6 |
| Part 5.1 — multi-agent shared infrastructure | 8 | 6 |
| Part 8 — evaluation | 10 | 8 |
| Part 10 — presentation | 12 | 10 |
| Midterm guarantees, workbook, README, code | 4 | 0, 7, 9 |
| **Total** | **100** | |

**Warning:** Parts 2, 4, and 5 are capped at half credit if they lack failure-based justification **and** an ablation. The assignment also contains an AI-use restriction: it authorizes specific tools and the Agentic TA, while stating that **other public AI tools may not write project code, workbook answers, or slides**. Since you have been using Codex and ChatGPT for coding assistance, **clarify permissible assistance with the instructor before submitting this work**. This milestone checklist is a planning aid, not code or workbook answers.

## Extra credit — only after required milestones

- [ ] Optional **2D Hybrid planning** (up to +5): evidence for outer plan, inner ReAct, reflection, within-step retry, plan revision, and post-plan audit.
- [ ] Optional **Part 6 human oversight** (up to +15): measurable confidence-gated HITL, HOTL review queue, or asynchronous webhook review; preserve the existing write approval gate.
- [ ] Optional **Part 7.1 agentic UI** (+3): Chainlit or another approved framework showing plans, tools, agent messages, and approval actions.
- [ ] Optional bonuses: own MCP server used by a second client (+3), MCP resource/prompt changing behavior (+2), HMAC-signed cross-process agent messages (+2).

## Immediate next steps (as of Nov 21)

1. **Confirm approval and compliance:** Verify Idea 9 / your selected feature, the MCP server combination, and the allowed LLM/coding assistance policy.
2. **Recover and compare the midterm baseline:** Restore the ReAct/router/`ToolResult`/memory/approval guarantees and save actual failure traces before adding more architecture.
3. **Make Wikipedia genuinely assignment-compliant:** Runtime discovery, 2–4 tool allowlist, timeout/cancellation, audit events, typed errors, and offline fixtures.
4. **Finish the three golden On This Day requests** with Wikipedia MCP + MusicBrainz/ListenBrainz in the **same session**.
5. **Implement Plan-and-Execute and Validator-as-Wrapper**, including logged behavior and `--disable` flags.
6. **Build the pipeline skeleton and checkpoint store before Dec 1**; then prioritize fault injection, ablations, workbook, and demo over optional features.

**Suggested final demo request:** “What happened in music history on this date? Build a short playlist of recordings related to the events, filtered by my ListenBrainz history. Explain every choice with a Wikipedia source and a verified MusicBrainz recording.”

---

*Source: user's supplied “CSCI 391 — Final Project: Encore Ensemble” assignment. Recommendations/pattern selections are proposals, not asserted approvals or implementation status.*
