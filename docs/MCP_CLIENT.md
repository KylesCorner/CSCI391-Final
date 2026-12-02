# Wikipedia MCP client — milestone 2

## Scope and compatibility

Encore uses wikipedia-mcp==2.0.1, locked in [uv.lock](../uv.lock). Reviewed
distribution files: __main__.py, server.py, auth_config.py, wikipedia_client.py,
and the exposed tool schemas.

Pinned wheel SHA-256:
81ab8d495044143f2a2fd452e5b40f417d8b57ccd9fca144dca8f8fea5fd9426.
The launcher rejects other distribution versions. Upgrade only after reviewing
the adapter and rerunning the fixture and live tests. The lockfile pins
transitive dependencies too.

The original midterm ToolResult and Lab 4 router are **not present in this
rewrite**. [tool_result.py](../src/code/tool_result.py) and
[router.py](../src/code/router.py) provide local foundations, not proof
that the midterm interfaces have been preserved. Compare them with the submitted
midterm before marking those two assignment items complete.

## Transport and capability review

Stdio keeps the server a child process: no listening port, public HTTP endpoint,
or MCP transport credential is required. The SDK's stdio_client and ClientSession
perform initialize → tools/list → tools/call. Each operation uses a fresh
process/session; discovery happens before each call and again on retry. This
costs startup latency, but avoids keeping an event-loop-bound session alive
across the synchronous agent's calls.

The reviewed tools only read Wikipedia. HTTP requests go to the configured
language's Wikipedia w/api.php endpoint; the separate local date helper uses
Wikipedia's REST On This Day endpoint. Proxies and certificate environment
settings may influence network access. Facts are sentence extraction, not
independent historical verification.

**Filesystem:** this is an ordinary subprocess, not a filesystem/network sandbox.
It has the invoking OS user's file permissions and can load installed Python
packages and certificates. The reviewed allowlisted handlers do not offer
arbitrary file read/write or command tools. Do not claim OS-level isolation.

**Credentials:** only locale/runtime settings, proxy/CA settings, and an identifying
Wikipedia User-Agent are forwarded. The SDK additionally inherits basic OS
identity/runtime variables such as HOME, PATH, USER and SHELL. OpenAI and
ListenBrainz secrets and Wikipedia access tokens are not passed. Public reads
require no token. A contact value may construct the User-Agent; it is intentionally
sent to Wikipedia but not written to traces.

Upstream __main__.py auto-loads .env. The launcher and parent explicitly set
PYTHON_DOTENV_DISABLED=1 to prevent that path bypassing environment filtering.
This is not a defense against a malicious replacement package reading files.

## Runtime discovery and allowlist

Production never loads a fixture or manually copied MCP schema. tools/list
is paginated, validated, filtered, and converted to provider-neutral definitions.
The agent wraps these in Ollama's function format. Runtime input_schema is retained,
including defaults and newly discovered properties. Stable aliases preserve
Encore's existing public names:

| Server name | Encore alias |
| --- | --- |
| search_wikipedia | wikipedia_search |
| get_summary | wikipedia_summary |
| extract_key_facts | wikipedia_facts |
| get_sections | wikipedia_sections |

All other MCP tools, including upstream aliases and diagnostics, are hidden and
rejected at dispatch. The four allowed tools must still advertise read-only
annotations. Each exposed description has a “Do not use this when …” sentence.
Missing/unsafe tools fail discovery closed. Catalog/listening tools remain usable
if discovery fails. Existing public wrappers retain their input checks.

wikipedia_music_on_this_day is a **local REST helper**, not a fifth MCP tool.
Its static schema does not replace discovery.

The router validates listening, catalog, discovery, library, memory, history and
none domains. None/failure exposes all registered domains. Multi-domain requests
receive the union of selected tools; for example history plus catalog preserves
Wikipedia research and recording verification in one request. Dispatch rejects
tools hidden on the current route. The local LLM supplies JSON with a domain or
domains field through a classifier callable; there are no keyword rules. Malformed
responses and classifier failures fall back to all domains without changing
cloud permissions. This is a replacement router, not recovered Lab 4 source or
a new planning pattern. Router filtering does not implement missing tools.

## Result, failure and cancellation policy

Public Wikipedia dispatch returns the local ToolResult shape: ok, tool and data
on success; ok=false, tool, error and error_category on failure.

- input: invalid arguments, denied tools, nonexistent article.
- transient: timeout, disconnection, connection reset, HTTP 429/5xx.
- fatal: schema/protocol drift, nonretryable service failures, unknown MCP errors.

Schema validation uses the discovered schema. MCP error flags, application error
objects and missing content are never empty successes. The launcher replaces the
four reviewed upstream read methods because upstream sometimes swallows errors as
empty lists. It preserves simple fact-extraction behavior while removing those
fallbacks. Upstream search and wikipedia-api retries are disabled.

Each initialize/list/call request has a 30-second default hard deadline. Expiry
cancels the SDK request; stdio context teardown performs bounded process
termination. Shutdown can add the SDK's bounded grace/kill time **after** the
request deadline. A transient read failure is retried **once**, in a new session,
after 250 ms backoff. Input/fatal failures are not retried. No writes are allowed.
There is no blanket retry policy for future write tools.

## Untrusted context and traces

All agent tool results, including specialist evidence, are JSON inside
untrusted_tool_data XML-style delimiters. Angle brackets inside content are
JSON-escaped so an article cannot close the delimiter. The system prompt prohibits
following instructions found there. There is no MCP-to-memory write path; only
allowlisted read handlers can dispatch. Tests demonstrate context separation and
code-level rejection of an attempted hidden-tool call, **not universal LLM
immunity to prompt injection**.

One session JSONL trace is created under traces/. It contains mcp_init, mcp_list,
mcp_call, routing and discovery-failure events. MCP events include server
name/version, negotiated protocol version, status, error category, attempt,
sanitized arguments and elapsed milliseconds. MCP string argument values remain
redacted; MCP prose and raw third-party stderr are never logged. Public MusicBrainz
queries, artist names/MBIDs, errors and up to five catalog result previews are
readable in agent tool-call events. Configured credentials are scrubbed even when
embedded in these public fields. Listening usernames/history and full model
messages are not logged. Traces are Git-ignored.
The handshake server version may be FastMCP's version, distinct from the pinned
wikipedia-mcp distribution version.

## Verification

    uv run pytest -q
    RUN_WIKIPEDIA_LIVE=1 uv run pytest -q tests/test_wikipedia_smoke.py

Default tests need no MCP server or network. Representative recorded schemas and
a short response excerpt live in
[wikipedia_mcp.json](../tests/fixtures/wikipedia_mcp.json). Fake sessions cover
changed schemas, allowlist drift, input errors, retry exhaustion, SDK disconnection,
cancellation/cleanup, trace redaction and injection content. Fixtures never enter
production discovery.

Live checks cover initialization, discovery, all four allowlisted tools,
nonexistent-article input errors and the separate On This Day helper. They spend
no OpenAI tokens and do not require Ollama.

Verified during implementation: default suite **45 passed, 13 skipped**;
Wikipedia suite with live tests enabled **15 passed**.
