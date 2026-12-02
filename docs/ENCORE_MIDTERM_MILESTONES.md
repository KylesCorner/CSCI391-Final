# Encore — CSCI 391 Midterm Milestone Checklist

**Course:** CSCI 391 — Agentic Artificial Intelligence (Autumn 2026)  
**Assignment:** *Midterm Project: Encore — A ListenBrainz Music Agent That Remembers*  
**Source:** `CSCI 391 — Midterm Project_ Encore.pdf` (original 61-page course handout)  
**Purpose now:** Audit and restore midterm guarantees in the ongoing **Encore Ensemble** final-project rewrite.  
**Status key:** `[ ]` not yet verified in the current repository; mark `[x]` only after demonstrating it. A smoke-test pass is not sufficient to claim an entire milestone complete.

> **Historical deadlines:** Checkpoint 1 was **Thu Oct 8, 2026**; Checkpoint 2 was **Thu Oct 22**; presentations were **Nov 3 and 5**; and the midterm submission deadline was **Thu Nov 5 at 11:59 p.m.** These dates have passed. The checklist below is organized by engineering dependency, not by the past calendar.

## Milestone 0 — Restore the midterm baseline (Prerequisites, Part 0)

- [ ] Confirm the existing Encore code runs in **online** and **offline** modes, including cheap/expensive model tiers and the Lab 4 tool router.
  - [x] Offline unit suite passes: **45 passed, 13 skipped** (audit November 21, 2026). This is not an offline runtime demonstration.
  - [ ] Demonstrate an offline agent runtime and verify the original Lab 4 router; `--local-only` disables OpenAI, not network tools.
- [ ] Connect a ListenBrainz account, verify that it is receiving listens, and check the intended Spotify or Apple Music connection if export is part of the demo.
  - [x] Live token validation succeeded and the token matches the configured `LISTENBRAINZ_USER` account.
  - [x] Live recent-listens read succeeded; latest returned listen was dated **November 21, 2026 (UTC)**.
  - [ ] Verify the Spotify/Apple Music connection if export will be demonstrated; otherwise explicitly document it as not applicable.
- [ ] Configure `LISTENBRAINZ_TOKEN`, `LISTENBRAINZ_USER`, `ENCORE_USER_ID`, and `CONTACT_EMAIL` (or equivalent documented configuration); keep secrets out of version control.
  - [x] `LISTENBRAINZ_TOKEN` and `LISTENBRAINZ_USER` are configured. Preserve these existing environment names.
  - [x] Existing `MUSICBRAINZ_CONTACT` supplies the identifying contact; retain this name rather than introducing `CONTACT_EMAIL`.
  - [x] The project-root environment file is ignored and untracked; no commits touching that file were found in the available Git history.
  - [ ] Configure a local user identity (`ENCORE_USER_ID` or a documented equivalent) and provide a credential-free configuration example.
- [ ] Verify identifying User-Agent, separate service rate limits, respect for ListenBrainz rate-limit headers, and caching of stable MusicBrainz reads.
  - [x] Brainz clients send an identifying User-Agent; MusicBrainz requests have a shared 1.1-second throttle.
  - [ ] Implement ListenBrainz rate-limit-header handling and stable MusicBrainz caching across requests. The agent's per-request cache is not a stable catalog cache.
- [ ] Ensure token values never enter prompts, traces, memory, screenshots, or source control.
  - [x] Audit found no configured token values in **65 scanned tracked files and local trace files** (November 21, 2026).
  - [ ] Verify comprehensive redaction/prevention and screenshot hygiene; a clean current-file scan does not establish the full guarantee.

**Acceptance evidence:** Offline run, live ListenBrainz read, configuration example without credentials, and API smoke-test trace.

**Audit status (November 21, 2026):** Live ListenBrainz read verified. Offline runtime demonstration, credential-free configuration example, and a sanitized Brainz API smoke-test trace remain outstanding. Parent items stay unchecked until all their requirements are verified; checked subitems record completed portions only. No environment names or values were changed.

## Milestone 1 — Agent foundations and bounded ReAct loop (Parts 1–2; 10 points)

- [x] Document the **four-question rule**: open-ended trajectory, variable inputs, open output space, and genuine external action. See [execution design](AGENT_EXECUTION.md).
- [x] Map all **five agent parts** to code: model, tool set, memory, loop, termination. Memory at this stage is session-only.
- [x] Accept free-text multi-turn requests and allow the model to choose its next tool from observed results; avoid hard-coded request-specific sequences. API and interactive CLI implemented; follow-up/observation behavior tested offline.
- [x] Enforce a **maximum of 12 ReAct steps per request**, with a configurable override for reproducible tests. No hidden extra reasoning turn after exhaustion.
- [x] Implement the five loop-owned termination statuses: `answered`, `answered_low_confidence`, `stuck`, `budget_exceeded`, `policy_halt`. All five have deterministic tests; policy_halt is an executor hook, not the later write-approval gate.
- [x] Make `final_answer` structured, with status, answer, confidence (`high|medium|low`), and sources; override inconsistent model status in code. Plain-text responses normalize to the same contract; independent source validation remains future work.

**Acceptance evidence:** A trace showing multiple action/observation turns, an over-budget case, and an explicit status for each test case.

**Implementation evidence:** [ReAct unit tests](../tests/unit/test_react_loop.py) assert multi-step observations, final trace events, budget enforcement and explicit statuses. [Agent tests](../tests/test_agent_smoke.py) verify follow-ups and replaceable execution. No live-model multi-turn demonstration or submission trace bundle was produced by these offline tests.

## Milestone 2 — Complete the required tool set and domain router (Parts 3 and 6)

The assignment names **19 tools** (18 actions plus `final_answer`) across six router domains. Audit by **name and behavior**, not merely by total tool count.

- [x] **`listening`:** `get_recent_listens`, `get_feedback`. Recent listens reuse `listenbrainz_recent_listens`; no duplicate alias registered.
- [x] **`catalog`:** `search_recordings`, `lookup_artist` (relationships), `get_top_recordings_for_artist`, `verify_recordings`. Search/artist lookup reuse their existing `musicbrainz_*` tools.
- [x] **`discovery`:** `get_fresh_releases`, `lb_radio` (`easy|medium|hard`).
- [x] **`library`:** `find_playlists`, `create_playlist`, `add_playlist_items`, `remove_playlist_items`, `set_feedback`, `export_playlist`, `delete_playlist`. Offline API-contract tests; live writes/export integration not exercised.
- [x] **`memory`:** `search_past_sessions`, `search_music_knowledge`, `note_preference`. Minimal user-scoped SQLite implementation; lexical search requires application-ingested entries, not an automatic memory pipeline.
- [x] **Control:** `final_answer` is always available.
- [x] Router uses the enum `listening|catalog|discovery|library|memory|none`; validates JSON output and safely falls back to all domains on router failure. Existing `history` extension retained.
- [x] Write tool descriptions with inputs, use cases, **“do not use when…”** guidance, recovery advice for missing parameters, side effects, and idempotency.
- [x] Keep tool schemas flat; validate enums and trim oversized results before reinserting them into the model context.

**Acceptance evidence:** Complete registry listing, router traces showing domain selection and fallback, and tests for malformed tool arguments.

**Implementation evidence:** [Music tool inventory and limitations](MUSIC_TOOLS.md), [new tool tests](../tests/unit/test_music_tools.py), [router tests](../tests/test_router.py), and [agent integration tests](../tests/test_agent_smoke.py). The registry has ten existing Brainz tools plus fifteen missing capabilities, with no duplicate aliases. Offline runs exercise route/approval traces; no live-provider acceptance trace bundle or live write demonstration is claimed.

## Milestone 3 — ToolResult contract, errors, and polite HTTP (Parts 0, 4; within 15-point tool rubric)

- [ ] Return `ToolResult(success, data, error, error_category)` from every required tool (or a documented equivalent that satisfies the contract).
- [ ] Classify errors as **`transient`**, **`input`**, **`resource`**, or **`fatal`**.
- [ ] Enforce **5-second read** and **15-second write** timeouts, with a justified measured override for slow reads (starter allows 15 seconds for recent listens).
- [ ] Retry transient failures in the **loop**, with exponential backoff, jitter, and rate-limit-header compliance; do not let the LLM implement sleeping/retries.
- [ ] Treat missing matches and declined approvals as explicit resource errors, not silent empty successes.
- [ ] Stop clearly on fatal authentication/access failures (401/403) or persistent service errors.

**Acceptance evidence:** Fault-injected 429/503, invalid argument, missing recording, and invalid credential tests; corresponding traces.

## Milestone 4 — Safe playlist writes and approval gate (Part 4; 5 points)

- [ ] Gate writes in the **executor loop**, not in the model prompt alone; display a human-readable summary before approval.
- [ ] Always require explicit confirmation for `export_playlist` and `delete_playlist`; permit other writes without an extra prompt only when the **current** user message explicitly requests that exact change.
- [ ] Require same-session MusicBrainz verification (`verify_recordings` or search result) for every recording MBID written to a playlist.
- [ ] Mark Encore-created playlists and look for existing ones before creation, to avoid duplicates on retry.
- [ ] Restrict playlist deletion to Encore-created playlists; reject wider deletions with `policy_halt`.
- [ ] Return a resource error on rejection and never retry a rejected write.

**Acceptance evidence:** Approved write, rejected write, duplicate retry, unverified MBID rejection, and forbidden delete demonstrations.

## Milestone 5 — Working and procedural memory (Part 5; 6 + 3 points)

- [ ] Define and log a **working-memory token budget**; implement rolling compression of old turns/tool outputs at a documented threshold.
- [ ] Preserve the active playlist, pending approvals, recent referents (e.g. “the second song”), and key constraints across compression.
- [ ] Archive raw session messages to a log rather than inserting full raw transcripts into episodic memory; selectively discard no-longer-useful tool outputs.
- [ ] Front-load the prompt in this order: critical constraints, current objective, key user facts, relevant retrieved memory, conversation.
- [ ] Maintain a small persistent or session-backed **hot-state** key-value store for active entities, tool counts, and pending actions.
- [ ] Version `prompts/system_v1.md` (or equivalent) with a changelog, stay within **700 words**, and reinject nonnegotiable rules every call.
- [ ] Retain only few-shot examples justified by observed behavior; document their benefit.

**Acceptance evidence:** Compression trace with correct follow-up resolution; prompt version/changelog and working-memory tests.

## Milestone 6 — Episodic memory across sessions (Part 5; 9 points)

- [ ] Write a **structured summary at the end of every session**, even a failed one, with: `decisions`, `preferences`, `open_threads`, `key_facts`, `errors`, and `topics`.
- [ ] Use a separate cheap-model **factual quality check**; flag questionable memories as low weight and “verify before using.”
- [ ] Deduplicate similar memories (assignment example cosine threshold **0.92–0.95**, with your chosen threshold justified).
- [ ] Store `user_id`, timestamp, topics, quality flag, and embedding model name/version.
- [ ] On session start, retrieve same-user memories from the first user message, rerank by similarity **and recency**, and inject the top **2–3** with dates and a staleness warning.
- [ ] Expose `search_past_sessions` for in-session “last time” questions.
- [ ] Demonstrate a **two-session** preference/recommendation flow where session 2 genuinely uses session 1.

**Acceptance evidence:** End-of-session summary, quality/dedup traces, start-of-session retrieval trace, and two separate sessions.

## Milestone 7 — Semantic-memory knowledge base and retrieval evaluation (Part 5; 8 points)

- [ ] Build an indexed knowledge base from ListenBrainz docs, MusicBrainz API docs, and a **30-entry original genre/mood glossary**.
- [ ] Implement `search_music_knowledge` returning the relevant chunks and their sources.
- [ ] Author at least **20 question → evidence-chunk** retrieval evaluation cases.
- [ ] Compare **two chunking strategies** on the same corpus and questions; report **top-3 recall** for each.
- [ ] Implement and measure **one** retrieval improvement: hybrid BM25+vector retrieval **or** contextual prefixes.
- [ ] Document embedding model/token limit and refuse to mix incompatible embeddings without reindexing.

**Acceptance evidence:** Build script, corpus manifest, evaluation questions, chunking comparison, and recall table.

## Milestone 8 — Retention, privacy, and failure-mode demonstrations (Part 5; 4 points)

- [ ] Document an episodic-memory **90-day TTL** and a bounded per-user store (e.g. 50 recent summaries).
- [ ] Implement **summarize → promote standing preferences → archive/remove old summaries** rather than simply discarding old experience.
- [ ] Provide `--now` or equivalent time override so retention can be tested without waiting 90 days.
- [ ] Implement `--forget` keyed by `ENCORE_USER_ID`, clearing episodic memories, preferences, hot state, archived logs, and relevant local records **without touching ListenBrainz history**.
- [ ] Test that `--forget` leaves **zero remaining** data for that user, and prints counts deleted.
- [ ] Demonstrate **stale-memory conflict**, **memory pollution**, and **embedding-version mismatch** scenarios; treat external tool data as untrusted input.

**Acceptance evidence:** Retention test, deletion test, and three failure-mode traces documented in Workbook B.

## Milestone 9 — Reliability, observability, and reproducible failures (Part 6; 10 points)

- [ ] Use cheap/expensive tiers for their assigned roles; log the exact model ID and tier for each call, including embedding model version.
- [ ] Reinject critical constraints each call; validate structured router, tool, summary, quality-check, and final-answer outputs.
- [ ] Write **one JSONL trace per session**, including `llm_call`, `tool_call`, `route`, `approval`, `memory_read`, `memory_write`, `compress`, and `final` events as applicable.
- [ ] Include timestamps, session ID, tokens, latency, errors, retries, model versions, and appropriate sanitized tool arguments in traces.
- [ ] Add `--inject <file.json>` supporting `transient_rate` (fixed seed; injected 429/503) and `max_steps` overrides.
- [ ] Verify no secret values or raw authorization headers ever enter the log.

**Acceptance evidence:** Schema-valid traces, injected-failure run, and a redaction check.

## Milestone 10 — Midterm evaluation suite (Part 7; 10 points)

- [ ] Prepare at least **30 held-out requests**: **10 happy path, 10 boundary, 10 failure**, with correct outcomes defined **before** execution.
- [ ] Run **five** requests **three times each**, measuring variation in answers, tools, and termination status.
- [ ] Run at least **five two-session memory scenarios**, including a stale-memory case.
- [ ] Report semantic-retrieval top-3 recall for the two chunkers and chosen improvement.
- [ ] Run deterministic fault injection for a transient failure and step-budget exhaustion.
- [ ] Write `results.csv` with: `request_id, run, category, status, correct, tool_calls, llm_calls, retries, compressions, memory_reads, peak_tokens_in, total_tokens_in, total_tokens_out, est_cost_usd, latency_s`.
- [ ] Analyze **at least two failures** candidly in Workbook C (model, tool, prompt, or memory-architecture cause; concrete correction).

**Acceptance evidence:** Evaluation set, reproducible runner, `results.csv`, variance table, memory scenarios, retrieval recall, failure analysis.

## Milestone 11 — Documentation, workbook, demo, and archive (Parts 9–10; 15 + 5 points)

- [ ] Write `README.md` with installation/run steps, memory-store design, retention policy, dedup threshold, model/tool versions, and known limitations.
- [ ] Submit the code and `prompts/` changelog plus knowledge-base build/evaluation files.
- [ ] Include **at least five session traces**, covering a two-session memory demonstration and fault injection.
- [ ] Complete the Student Workbook: **A design decisions, B memory/failure evidence, C evaluation/failure analysis**, grounded in code and trace lines.
- [ ] Prepare **at most 10 slides** and a **10-minute presentation + 3 minutes of questions**. Show a **two-session memory demo**, an approved write, agent/router/memory architecture, evaluation/retrieval results, and a real failure with its fix.
- [ ] Prepare a **backup demo recording ≤4 minutes** and keep `.env`, API keys, private memory, and other users' data off screen.
- [ ] Keep `.env`, `memory/`, and `.cache/` ignored by Git; verify the archive/repository is free of secrets.

**Acceptance evidence:** Repository or ZIP, README, completed workbook, trace bundle, results, slides, and demo recording.

---

## Original grading crosswalk (100 points)

| Component | Points | Milestone |
|---|---:|---|
| Agent foundations | 10 | 1 |
| Tools and API integration | 15 | 2–3 |
| Safe writes | 5 | 4 |
| Reliability and observability | 10 | 2, 3, 9 |
| Working memory | 6 | 5 |
| Episodic memory | 9 | 6 |
| Semantic memory | 8 | 7 |
| Procedural memory | 3 | 5 |
| Retention, privacy, hygiene | 4 | 8 |
| Evaluation | 10 | 10 |
| Final presentation | 15 | 11 |
| Workbook, README, code quality | 5 | 11 |
| **Total** | **100** | |

### Optional midterm bonuses (not required for full credit)

- [ ] **+3:** Neo4j artist relationships with a routed `query_artist_graph` tool and cost justification.
- [ ] **+2:** Measure **both** hybrid retrieval and contextual prefixing separately.
- [ ] **+2:** Replace Chroma's default embedding model and measure the same retrieval questions against the default.

---

## Practical restoration order for the current Encore rewrite

The rewrite has working pieces of LLM and API integration, but this checklist deliberately **does not mark them complete without checking the current repository**.

1. **Audit first:** compare `agent.py`, `llm.py`, `tools.py`, `brainz.py`, and your existing memory modules with Milestones 1–4 and 9. The newer 14-tool registry alone does **not** meet the original 19-tool contract.
2. **Restore account safety:** approval gate, same-session verification, write tools, loop-owned statuses, timeouts, and error categories.
3. **Restore all four memory types:** especially actual two-session episodic recall, semantic retrieval evaluation, and the `--forget` data-deletion guarantee.
4. **Preserve the old 30-request baseline:** the *Encore Ensemble* final explicitly expects it for regression comparisons.
5. **After the midterm baseline is verified**, add the Wikipedia MCP and final-project planning, single-agent, and multi-agent patterns.

> **Academic-integrity check:** The midterm handout authorizes OpenRouter models for the agent/evaluation and course-specific assistance, and says other public AI tools may not write the submission's code, workbook answers, or slides. Before using external coding agents or OpenAI models for graded work, confirm what your instructor permits. This milestone checklist is a planning aid, not a completed submission.

**Source pages:** CSCI 391 Midterm Project: Encore, original PDF pages 3–35 and 45–51 (requirements, rubric, original checkpoints, and submission instructions).
