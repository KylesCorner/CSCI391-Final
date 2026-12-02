# Router evaluation and recovery

The model classifies domains; there are no regex/keyword overrides. The prompt
distinguishes personal ListenBrainz activity and existing feedback (`listening`)
from public biographies/events (`history`), recording identity (`catalog`) and
feedback changes (`library`). Valid JSON can still contain a wrong domain.

Offline tests check schema filtering, fallback, approval and recovery behavior:

```sh
uv run python -m pytest -q tests/test_router.py tests/test_agent_smoke.py tests/unit/test_react_loop.py
```

Those tests use mock responses. They do not prove that Qwen classifies actual
language correctly. Evaluate the configured Ollama model separately:

```sh
RUN_ROUTER_LIVE=1 uv run python -m pytest -q -s tests/test_router_live.py
```

This runs eight public fixture prompts, including the reported recent-listens
failure, paraphrases, feedback, music history, catalog and mixed-domain requests.
Each case asserts the expected domain set and rejects a fallback as an evaluation
failure. It prints domain decisions, not credentials. The suite skips unless the
flag is exactly `1`. It uses existing Ollama configuration without changing any
environment names. It never calls OpenAI, music APIs, MCP servers or write tools.
Network access to the lab server is required. A successful run is a small live
regression evaluation, not a statistical guarantee of future classification.

If routing is wrong and the executor returns an empty reply or requests a tool
outside its route, the [ReAct loop](../src/code/react_loop.py) can recover once
within its existing budgets. The agent broadens only already-registered schemas;
unknown tools remain unknown and writes still require approval. It cannot detect
every irrelevant tool choice or wrong final answer. See
[execution design](AGENT_EXECUTION.md#one-shot-route-recovery).
