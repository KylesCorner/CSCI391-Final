# Encore Ensemble

CSCI 391 final project — local-first, evidence-grounded music research and historical playlist drafting with MusicBrainz, ListenBrainz and Wikipedia MCP.

Encore uses Ollama for local inference, a bounded single-agent research workflow, and a specialized read-only ensemble for supported calendar-based music-history requests. OpenAI is an optional cloud provider on eligible paths, not a dependency for local-only evaluation. The system distinguishes verified findings from unsupported or incomplete results. It does not promise exhaustive history coverage or successful personalized recommendations for every request.

**Evaluation freeze:** `f633c35ef7b423bbc6ba26556771bc723a1f964a` (Milestone 7). The subsequent documentation update does not modify the evaluated runtime. See [evaluation evidence](docs/FINAL_EVALUATION.md) and [submission review](docs/SUBMISSION_REVIEW.md).

## Setup

Requirements: Python 3.14 or newer, `uv`, a reachable trusted Ollama instance with the configured model and embedding model, and network access to the music providers for online operation. The evaluated environment was Linux/POSIX; the checkpoint and evaluation tooling uses file permissions and process locking. Use the committed lockfile:

```sh
uv sync --locked
uv run --locked pytest -q
```

Configure a private project-root `.env` for live operation. Example settings (replace placeholders with your own values; never commit credentials):

```dotenv
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3:8b
OLLAMA_NUM_CTX=16384
OLLAMA_EMBED_MODEL=nomic-embed-text
MUSICBRAINZ_CONTACT=your-contact@example.com
ENCORE_USER_ID=local-demo
# For configured-account personalization, supply your own ListenBrainz account:
# LISTENBRAINZ_USER=your-username
# LISTENBRAINZ_TOKEN=your-token
```

Use a trusted Ollama endpoint; a remote Ollama server receives model inputs. Public Wikipedia requests require an identifying User-Agent or contact value, not an access token. The embedding model must already be available to Ollama; build the document-only semantic index before using online semantic retrieval:

```sh
uv run --locked python src/code/semantic.py index
```

`--disable semantic` and `--disable episodic` independently disable these features, not the legacy preference tools. Set an identity (`ENCORE_USER_ID` or `LISTENBRAINZ_USER`) for online durable ensemble runs. `--local-only` disables commercial inference, **not** provider network access. See [CLI options](docs/CLI.md), [semantic memory](docs/SEMANTIC_MEMORY.md) and [runtime modes](docs/RUNTIME_MODES.md).

## Run Encore

The final launcher is `src/code/encore.py`. It chooses the ensemble automatically for supported online read-only historical requests. The original `src/code/agent.py` remains available for baseline evaluation and single-agent use.

### Offline smoke test

```sh
uv run --locked python src/code/agent.py --mode offline --json \
  'Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID.'
```

This is a synthetic, scripted fixture, not a real catalog search or an LLM benchmark.

### Golden live requests

Use a larger budget than the default 12 steps and 16 calls for historical investigations. The final paired ensemble benchmark used 35/35; larger requests can still exhaust those limits.

```sh
uv run --locked python src/code/encore.py --local-only --debug \
  --max-steps 35 --max-tool-calls 35 \
  'What happened in music history on November 21? Give me two sourced events and related verified recordings.'

uv run --locked python src/code/encore.py --local-only --debug \
  --max-steps 35 --max-tool-calls 35 \
  'Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording.'

uv run --locked python src/code/encore.py --local-only --debug \
  --max-steps 35 --max-tool-calls 35 \
  'Build an On This Day playlist based on my ListenBrainz tastes. Omit any event without a reliable date or recording match.'
```

The last request uses the current calendar date and configured ListenBrainz account. It drafts a playlist; it does not save one. Use an explicit date when repeatability matters. The default playlist target is ten unique recordings; an explicit smaller count may be more tractable. The final evaluation documents shortfalls on the larger requests.

### Single-agent control and interactive use

```sh
uv run --locked python src/code/encore.py --local-only --debug \
  --disable multi_agent --max-steps 35 --max-tool-calls 35 \
  'Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording.'

uv run --locked python src/code/agent.py --local-only --interactive
```

`--disable` is repeatable. Supported components include `planning`, `validator`, `semantic`, `episodic`, `compression`, `history-composites`, `retries`, and, on `encore.py`, `multi_agent`. Disabling historical composites also disables the dependent dynamic planner. `--json` provides structured output; `--debug` exposes diagnostic trace information. `/clear` resets in-process conversation state, not durable storage.

## Architecture

```mermaid
flowchart TD
    U[Request: encore.py] --> S{Supervisor / eligibility}
    S -->|Supported online historical read| R[Research specialist]
    S -->|Other requests or multi_agent disabled| A[Single-agent workflow]
    R -->|ResearchMessage v1| M[Recording matching specialist]
    M -->|MatchingMessage v1| C[Curation specialist]
    R --> W[Wikipedia MCP and local date feed]
    M --> B[MusicBrainz]
    C --> L[ListenBrainz and catalog genres]
    R --> DB[(Private SQLite checkpoints)]
    M --> DB
    C --> DB
    C --> V[Supervisor rendering and final validator]
    A --> P[Router / ReAct / optional dynamic planner]
    P --> T[Restricted tool registry and memory]
    T --> V2[Single-agent final validator]
    V --> F[Grounded answer or disclosed shortfall]
    V2 --> F
```

The ensemble is a sequential dependency graph, not three concurrent conversational agents. Research and matching use independent local model action selectors and bounded tool loops. Curation uses deterministic preference and evidence ranking. Versioned Pydantic messages are validated at stage boundaries. The supervisor owns shared budgets, stage progression, checkpointing, rendering, final validation and eligible episodic writes. General questions, standalone historical questions, unsupported constraints, affirmative writes, private session requests, offline operation and deep/cloud synthesis use the single-agent path rather than being forced through the ensemble.

### Patterns and boundaries

| Pattern | Design | Observed tradeoff |
|---|---|---|
| Plan-and-Execute | Dynamic single-agent plan, dependency tracking and bounded revision on historical requests | 3/5 vs 1/5 complete with planning on/off; fewer calls and lower latency in this sample |
| Validator-as-wrapper | Bounded revisions and independent evidence checks after drafting | 4/5 in both arms; revision exhaustion can withhold an unsupported answer rather than complete the request |
| Supervisor / specialists | Read-only role-specific stages, typed handoffs, persistent shared budgets | 3/5 full task completion in both architecture arms; ensemble slower but durable recovery demonstrated |
| Memory and safety | Versioned procedural rules, document retrieval, episodic summaries, compression, approval and verification gates | Scope and privacy restrictions are intentional; retrieval and provider failures remain possible |

Dynamic planning belongs to the single-agent path. The ensemble has a fixed dependency order; disabling its planning instrumentation is not equivalent to removing that dependency graph. The ensemble comparison therefore changes topology and orchestration together. See [architecture details](docs/FINAL_ARCHITECTURE.md).

## MCP integration and failure policy

The reviewed `wikipedia-mcp==2.0.1` distribution is pinned in `uv.lock`. The launcher uses MCP SDK stdio sessions with runtime initialization, discovery and schema validation. A separate local Wikipedia REST helper provides the calendar feed; that helper is not an MCP tool.

| MCP server tool | Encore alias |
|---|---|
| `search_wikipedia` | `wikipedia_search` |
| `get_summary` | `wikipedia_summary` |
| `extract_key_facts` | `wikipedia_facts` |
| `get_sections` | `wikipedia_sections` |

Only reviewed read-only tools are exposed; hidden tools and unsafe schemas are rejected. The MCP subprocess receives a filtered environment and is not an OS sandbox. Tool text is untrusted data. Transient reads have a bounded retry in a new session, with per-operation deadlines; input and fatal failures are not retried. The system has no global early circuit breaker for a persistent MCP outage, so a sequence of failed reads can still consume the shared budget. See [MCP review](docs/MCP_CLIENT.md) for the wheel hash, transport, credential policy and limitations.

Required research/matching failure prevents unsupported completion. Optional curation failure can return verified unpersonalized fallback and disclose the shortfall. Budget exhaustion is explicit. Remote mutation is not exposed to the ensemble; write-capable single-agent tools retain approval and verification gates. The validator does not grant approval. Fault injection is explicitly opt-in and read-only:

```sh
uv run --locked python src/code/encore.py --local-only --debug \
  --inject evals/faults/mcp_down.json --max-steps 35 --max-tool-calls 35 \
  'Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording.'
```

Other reviewed scenarios are `mcp_crash_after_one.json` and `mcp_prompt_injection.json`. See [Milestone 7](docs/MILESTONE_7.md). The observed fault tests did not establish universal prompt-injection immunity.

## Checkpoints and memory

The default database is `checkpoints/ensemble.sqlite3`. Use a private directory (0700) and private database (0600); never commit it. For a new custom directory, create it with `mkdir -m 700` before using `--checkpoint-db`. Resume a printed run ID with the same configured identity, personalized account where applicable, and database:

```sh
uv run --locked python src/code/encore.py --local-only --debug --resume RUN_ID
```

A completed stage is restored without replay. An interrupted incomplete stage may repeat read-only work; charges and limits persist. Final rendering/validation may run again. Older checkpoint bindings may be incompatible with the final version. See [Milestone 6C](docs/MILESTONE_6C.md) and [6E](docs/MILESTONE_6E.md).

```sh
uv run --locked python src/code/encore.py --memory
# Deliberate user-scoped deletion, after preview and explicit confirmation:
uv run --locked python src/code/encore.py --forget
```

`--forget` covers configured-user recall and the selected checkpoint store, not remote account data, other users, backups, arbitrary database copies or the creation safety ledger. Do not use a real user's deletion as a synthetic test. Keep traces, memory, checkpoints, `.env` and unreviewed evaluation outputs private.

## Evaluation and limitations

The final evaluation contains 70 graded benchmark runs and a separate process-kill/resume acceptance test. The local-only configurations incurred zero commercial API cost; hardware compute and energy cost were not measured.

| Evaluation | Observed result |
|---|---|
| Original 30-request regression | 15/30 |
| MCP feature suite | 6/10 (including 3/3 fault cases) |
| Planning OFF / ON | 1/5 / 3/5 |
| Validator OFF / ON | 4/5 / 4/5 |
| Single-agent / ensemble full completion | 3/5 / 3/5 (both 5/5 under permissive case rubric) |
| Process interruption | 11/11 acceptance checks |
| Original midterm / final matched first runs | 20/29 / 15/29 |

The matched comparison shows a decline, not a general improvement over the midterm. Four adapted cases and one ungraded baseline limit comparison; excluding them gives 18/25 versus 12/25. The ensemble's main demonstrated advantage is checkpoint recovery, not better accuracy. Large historical requests may exhaust the budget before curation; unavailable providers, sparse historical evidence, unsupported query shapes and incomplete personalization are known limitations. Live providers are mutable; model tags are not immutable weight identifiers. The small ablation samples do not establish statistical significance.

See [final evaluation report and reproduction notes](docs/FINAL_EVALUATION.md). For setup and more detailed historical design documents, use the [documentation index](docs/README.md). Review the course's AI-use requirements and author-verify all documentation and grades before submission.
