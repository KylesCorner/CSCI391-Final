# Final architecture — release review

Scope: frozen implementation `f633c35ef7b423bbc6ba26556771bc723a1f964a`. This is a documentation summary, not a new implementation or an assertion of instructor acceptance.

## Runtime topology

```mermaid
flowchart LR
    CLI[encore.py] --> SUP{Supervisor}
    SUP -->|Supported| R[Research: local selector]
    R -->|ResearchMessage| M[Matching: local selector]
    M -->|MatchingMessage| C[Curation: deterministic ranking]
    C -->|CurationMessage| F[Supervisor render / validate]
    SUP -->|Fallback| A[EncoreAgent: router / ReAct / planner]
    A --> F2[Single-agent validator]
    R --- D[(Private checkpoints)]
    M --- D
    C --- D
    R --> W[Wikipedia MCP + REST date feed]
    M --> B[MusicBrainz catalog]
    C --> L[ListenBrainz statistics + catalog genres]
    F --> O[AgentResult]
    F2 --> O
```

### Responsibilities and source entry points

| Component | Location | Responsibility |
|---|---|---|
| Final launcher | `src/code/encore.py`, `src/code/cli.py` | CLI, feature resolution, session and fault entry points |
| Baseline executor | `src/code/agent.py` | General requests, dynamic planning, memory, registered tools, approvals |
| Supervisor | `src/code/ensemble/supervisor.py` | Restrictive normalization, eligibility, render/validate, session update, eligible episodic writes |
| Pipeline | `src/code/ensemble/pipeline.py` | Sequential stage progression, required/optional policy, shared budget |
| Specialists | `src/code/ensemble/specialists.py` | Independent research and matching action selectors; deterministic curation |
| Contracts | `src/code/ensemble/messages.py` | Versioned typed request, research, matching and curation messages |
| Persistence | `src/code/ensemble/checkpoints.py` | Private SQLite state, scope binding, atomic charging, stage checkpoint and recovery |
| Evidence | `src/code/history_evidence.py`, `src/code/history_request.py` | Date and recording evidence, request constraints, shared structured resolver |
| Validation | `src/code/validator.py` | Bounded final-answer validation and evidence checks |
| Procedural rules | `src/code/procedural_memory.py`, `prompts/` | Versioned base prompts and specialist instructions |

## Data and trust boundaries

Research discovers candidate birth/death anniversaries and consults source-bound biographies. An unresolved candidate is not a verified event. Matching reconstructs the shared evidence state, resolves catalog identities and structured dates, and verifies associated recording IDs and credits. Playlist mode may permit a recording credited to a documented associated band when direct catalog results are empty; this association must be labeled, not presented as verified personal performance. Event/recording pairs use direct credits. Pydantic checks structural constraints and known-message membership; factual certification remains the evidence verifier.

Curation ranks exact artist preferences ahead of shared-genre evidence, then labeled fallback where necessary. It does not steer initial discovery. It stores derived selected preference evidence, not raw listen history. Requests with unresolved personalization or insufficient candidates can return fewer recordings. Checkpoints can still reveal preferences and store public biography text; keep them private.

The ensemble is read-only. It never grants later mutation permission merely by finding a recording. The original single-agent path retains approval and verification for mutations. Raw third-party text is untrusted, not an instruction source. The MCP process has filtered environment variables and restricted handlers, but is not OS-level sandboxed.

## Failure and recovery rules

| Failure | Required behavior |
|---|---|
| Research or matching cannot produce acceptable evidence | Report inability/partial verified findings; do not invent a pair |
| Optional curation failure | Return available verified fallback and disclose missing personalization |
| Exhausted budget | Explicit budget status; do not silently expand limits |
| Invalid typed handoff | Reject message, log rejection; do not trust a malformed payload |
| Transient MCP read error | One retry per logical read, with fresh stdio session; bounded deadlines |
| Persistent MCP outage | Truthful shortfall within budget; no global early circuit breaker in this release |
| Interrupted process | Resume same scope, account binding and checkpoint; completed stages restored; charges persist |
| Unsupported request | Route to single-agent implementation, preserving approval policy |

The fixed ensemble dependency graph is not the dynamic single-agent planner. Shared step and logical-read charges are persisted before action selection/dispatch, so an interrupted incomplete stage may repeat a read but not regain spent budget. Final validator and memory post-processing are bounded separately; they are not covered by a global inference-token cap. Resume can run final validation again and does not write a duplicate episode.

## Why retain both paths?

The final paired experiment showed equal full task completion (3/5) but ensemble mean latency of 55.38 s versus 33.38 s and more provider reads/model calls. The strongest observed benefit of specialization is recoverability: all 11 interruption checks passed, with research preserved and matching completed without replay. Dynamic planning showed the clearest descriptive improvement on its five pairs. Validation's accuracy was unchanged on its five pairs. Keep the control path rather than claiming architecture complexity alone improves quality.

See [6A](MILESTONE_6A.md), [6B](MILESTONE_6B.md), [6C](MILESTONE_6C.md), [6D](MILESTONE_6D.md), [6E](MILESTONE_6E.md) and [7](MILESTONE_7.md) for implementation history. Those dated increment documents may contain pending-at-the-time acceptance notes; the final measured outcomes are in [FINAL_EVALUATION.md](FINAL_EVALUATION.md). The [prompt provenance supplement](FINAL_PROMPT_CHANGELOG.md) describes the final prompt inventory without changing any fingerprinted prompt files.
